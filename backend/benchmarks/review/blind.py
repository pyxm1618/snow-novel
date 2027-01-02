"""Offline intake for a pre-registered, single-chapter A / current B / candidate B comparison."""

import argparse
import json
import re
import secrets
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from app.editorial.gateway import Response, strict_object
from app.editorial.policy import digest
from benchmarks.exercise import check_quotes, require
from benchmarks.review.replay import (
    evidence_time,
    first_publication,
    same,
    verify_previous,
    verify_product,
)
from benchmarks.review.trace import blind_reads, check_original, exchanges

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Hash = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
Build = Annotated[str, Field(pattern="^[a-f0-9]{40}$")]
Count = Annotated[int, Field(gt=0)]
ARMS = ("direct", "current", "candidate")


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Plan(Form):
    source: Literal["offline-http", "endpoint"]
    edition_sha256: Hash
    chapter_version: Count
    visible: list[str] = Field(min_length=1)
    goal: Text
    current: Build
    candidate: Build
    model: Text
    model_revision: Text | None
    thinking: bool
    max_tokens: Count
    max_micro_cny: Count
    input_cny_per_million: Text
    output_cny_per_million: Text
    max_chars: Count
    max_wait_ms: Count
    viewport: Text
    improvement_rule: Text


class Rubric(Form):
    editor: Text
    effect: Text
    protect: Text
    counter: Text
    alternative: Text


def read(path):
    with path.open(encoding="utf-8") as source:
        return json.load(source, object_pairs_hook=strict_object)


def save(path, value):
    with path.open("x", encoding="utf-8") as out:
        json.dump(value, out, indent=2, ensure_ascii=False)


def assignment(plan, ticket):
    return {
        "order": list(ticket["labels"]),
        "plan": plan.model_dump(),
        "plan_sha256": ticket["plan"],
        "direct_messages": direct_messages(plan),
    }


def money(value):
    # Decimal accepts underscores, whitespace and non-ASCII digits as valid money.
    require(
        isinstance(value, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?", value),
        "Invalid monetary value",
    )
    number = Decimal(value)
    require(number.is_finite() and number > 0, "Missing unit price or cost")
    return number


def freeze(folder):
    plan = Plan.model_validate(read(folder / "plan.json"))
    rubric = Rubric.model_validate(read(folder / "rubric.json"))
    require(
        (plan.source == "offline-http" or plan.model_revision)
        and plan.current != plan.candidate
        and any(t.strip() for t in plan.visible),
        "Need two builds and a visible manuscript",
    )
    for price in (plan.input_cny_per_million, plan.output_cny_per_million):
        money(price)
    order = list(ARMS)
    secrets.SystemRandom().shuffle(order)
    ticket = {
        "assigned_at": datetime.now(UTC).isoformat(),
        "plan": digest(plan.model_dump()),
        "rubric": digest(rubric.model_dump()),
        "labels": {k: secrets.token_hex(12) for k in order},
    }
    save(folder / "private.json", ticket)
    save(folder / "assignment.json", assignment(plan, ticket))
    return digest(ticket)


def direct_messages(plan):
    return [
        {
            "role": "system",
            "content": "请独立审读正文，指出最值得保留或重看的写法，说明理由和调整代价。请勿代写。",
        },
        {
            "role": "user",
            "content": "作者目标：" + plan.goal + "\n正文：\n" + "\n".join(plan.visible),
        },
    ]


def load_assignment(folder, seal):
    ticket = read(folder / "private.json")
    plan = Plan.model_validate(read(folder / "plan.json"))
    rubric = Rubric.model_validate(read(folder / "rubric.json"))
    require(
        digest(ticket) == seal
        and ticket["plan"] == digest(plan.model_dump())
        and ticket["rubric"] == digest(rubric.model_dump()),
        "Assignment changed after freeze",
    )
    same(read(folder / "assignment.json"), assignment(plan, ticket), "frozen assignment")
    return plan, ticket, rubric.editor


def visible_quote(row, finding):
    """Match the author's short quote, omitting identifying navigation metadata."""
    if not (support := finding.get("checked_support")):
        return row["quote"]
    quote = support["quote"]
    excerpt = quote[:42] + "…" if len(quote) > 42 else quote
    return "系统核验原文 · " + excerpt


def product_text(plan, capture):
    report, trace = capture["report"], capture["trace"]
    req = report["request"]
    require(
        report["kind"] == "review"
        and report["mode"] == "full"
        and report["status"] == "complete"
        and report["report_revision"] == 1
        and req["scope"] == "chapter"
        and req["context"] in {"prefix", "target"}
        and req["version"] == plan.chapter_version
        and req["goal"] == plan.goal
        and type(req["max_tokens"]) is int
        and req["max_tokens"] == plan.max_tokens
        and not req["criteria"]
        and not req["subject"]
        and not req["chapter_type"]
        and not req.get("standard_options")
        and len(trace["reports"]) == 1
        and trace["reports"][0]["source_run_id"] == report["run_id"]
        and all(trace["reports"][0][k] == report[k] for k in ("front", "first_screen", "findings")),
        "Not an independent first report for the assigned task",
    )
    chapter = {
        "id": req["chapter_id"],
        "version": req["version"],
        "paragraphs": [
            {"id": t["paragraph_id"], "text": v}
            for t, v in zip(trace["target"], plan.visible, strict=True)
        ],
    }
    verify_product(plan, capture, chapter)
    blind_reads(chapter, report, trace, capture["wire"], [], ["literary", "commercial", "free"])
    drafts = {}
    for call, _, answer in exchanges(report, trace, capture["wire"]):
        if call["stage"] == "draft":
            for n, item in enumerate(answer["candidates"], 1):
                drafts[f"{call['route']}.{call['id']}.{n}"] = item
        elif call["stage"] == "omission":
            accepted = [s for s in trace["seals"] if s.get("stage") == "first_omission"
                        and s.get("proposal_receipt") == call["id"] and s.get("status") == "retained"]
            if accepted:
                require(len(accepted) == 1 and accepted[0]["candidate_id"] ==
                        f"{answer['route']}.{call['id']}.1", "Unbound supplemental identity")
                drafts[accepted[0]["candidate_id"]] = answer["candidate"]
    require(check_quotes(report["findings"], {chapter["id"]: chapter}) > 0, "No anchored findings")
    findings = {f["id"]: f for f in report["findings"]}
    require([i["id"] for i in report["front"]] == report["first_screen"], "Elided front")
    lines = []
    keys = ("judgment", "effect", "condition", "priority_reason", "cost")
    for row in report["front"]:
        source = findings[row["id"]]
        check_original(source, drafts[row["id"]])
        require(
            source["status"] == "verified"
            and row["quote"] == source["evidence"][0]["quote"]
            and all(row[k] == source[k] for k in keys),
            "Unverified or changed front",
        )
        fields = [row[k] for k in keys]
        fields.append(visible_quote(row, source))
        lines.append("\n".join(fields))
    require(lines, "Empty report")
    return "\n\n".join(lines)


def check_timing(plan, capture, calls, assigned, now, product):
    elapsed = capture["elapsed_ms"]
    require(type(elapsed) is int and 0 < elapsed <= plan.max_wait_ms, "Missing timing or timeout")
    wall = timedelta(milliseconds=elapsed)
    # Gateway and benchmark measure whole ms. A positive sub-ms recording uses 1 ms.
    tick = timedelta(milliseconds=1)
    require(wall < now - assigned + tick, "Elapsed time exceeds assignment window")
    created = evidence_time(capture["report"]["created_at"]) if product else None
    first, last = now, assigned
    for call in calls:
        start = evidence_time(call["started_at"])
        finish = evidence_time(call["finished_at"])
        require(assigned <= start <= finish <= now, "Missing, stale or inconsistent receipt")
        if created is not None:
            require(assigned <= created <= start, "Call outside product run")
        first, last = min(first, start), max(last, finish)
        if product or "elapsed_ms" in call:
            duration = call["elapsed_ms"]
            # The gateway timer excludes pre-call reservations and may round to zero.
            require(
                type(duration) is int
                and 0 <= duration <= elapsed
                and timedelta(milliseconds=duration) <= finish - start + tick / 2,
                "Invalid call duration",
            )
    # Overlapping calls consume the same wall time. Include gaps between calls.
    if product:
        published = first_publication(capture)
        require(last <= published <= now, "Publication outside product run")
        span = published - created
    else:
        span = last - first
    require(
        span <= wall + tick / 2 and span <= timedelta(milliseconds=plan.max_wait_ms),
        "Review span exceeds reported time or budget",
    )


def check_price(value, expected):
    require(
        money(value) == expected,
        "Different price or missing cost",
    )


def metering(plan, item, req, call, product):
    # Use the gateway's strict wire types. A direct reading can be plain text,
    # so the product-only JSON answer parser is not applicable here.
    usage = Response.model_validate(item["reply"]).usage
    inputs, outputs = usage.prompt_tokens, usage.completion_tokens
    input_upper = len(item["request"].encode()) + 1024
    hit, miss = usage.prompt_cache_hit_tokens, usage.prompt_cache_miss_tokens
    reasoning = (usage.completion_tokens_details or {}).get("reasoning_tokens")
    require(
        usage.total_tokens == inputs + outputs
        and 2 <= inputs <= input_upper
        and outputs > 0
        and (hit is None or hit <= inputs)
        and (miss is None or miss <= inputs)
        and (hit is None or miss is None or hit + miss == inputs)
        and (reasoning is None or (type(reasoning) is int and 0 <= reasoning < outputs)),
        "Invalid token usage",
    )
    if product or "max_tokens" in req or "reserved_cny" in call or "output_upper" in call:
        require(
            type(req["max_tokens"]) is int and outputs <= req["max_tokens"],
            "Invalid output token limit",
        )
    for key, expected in (
        ("input_tokens", inputs),
        ("output_tokens", outputs),
        ("input_upper", input_upper),
        ("output_upper", req.get("max_tokens")),
        ("cache_hit_tokens", hit),
        ("cache_miss_tokens", miss),
        ("reasoning_tokens", reasoning),
    ):
        if product or key in ("input_tokens", "output_tokens") or key in call:
            require(
                type(call[key]) is type(expected) and call[key] == expected,
                "Call usage differs from wire",
            )
    in_rate = money(plan.input_cny_per_million)
    out_rate = money(plan.output_cny_per_million)
    amount = (inputs * in_rate + outputs * out_rate) / 1_000_000
    check_price(call["cost_upper_cny"], amount)
    if product or "input_lower" in call:
        require(
            type(call["input_lower"]) is int and 2 <= call["input_lower"] <= inputs,
            "Invalid input token lower bound",
        )
    if product or "reserved_cny" in call:
        reserved = (input_upper * in_rate + req["max_tokens"] * out_rate) / 1_000_000
        check_price(call["reserved_cny"], reserved)
    return usage.total_tokens, amount


def independent(plan, capture, arm, ticket, used):
    require(
        capture["source"] == plan.source
        and capture["edition_sha256"] == plan.edition_sha256
        and capture["plan"] == ticket["plan"],
        "Changed task or provenance",
    )
    if arm != "direct":
        require(capture["build"] == getattr(plan, arm), "Wrong product revision")
    require(capture["fresh"] is True, "Replayed answer")
    assigned = evidence_time(ticket["assigned_at"])
    product = arm != "direct"
    total = 0
    cost = Decimal(0)
    wire = capture["wire"]
    common = {"source", "edition_sha256", "plan", "fresh", "elapsed_ms", "wire"}
    require(
        set(capture) == common | ({"report", "trace", "build"} if product else {"calls"})
        and isinstance(wire, list)
        and all(
            isinstance(item, dict)
            and set(item) == {"request", "reply"}
            and isinstance(item["request"], str)
            and isinstance(item["reply"]["choices"], list)
            and len(item["reply"]["choices"]) == 1
            and isinstance(item["reply"]["choices"][0], dict)
            and set(item["reply"]["choices"][0]["message"]) == {"role", "content"}
            for item in wire
        ),
        "Unexpected capture fields",
    )
    if arm == "direct":
        require(len(wire) == 1, "Open reading needs one independent response")
        (call,) = capture["calls"]
        calls = [call]
        request = json.loads(wire[0]["request"], object_pairs_hook=strict_object)
        require(
            request["messages"] == direct_messages(plan)
            and (
                "response_format" not in request or request["response_format"] == {"type": "text"}
            ),
            "Direct input differs from assignment",
        )
        text = wire[0]["reply"]["choices"][0]["message"]["content"]
    else:
        text = product_text(plan, capture)
        calls = capture["trace"]["calls"]
        run_id = capture["report"]["run_id"]
        require(isinstance(run_id, str) and run_id.strip() and run_id not in used, "Reused run")
        used.add(run_id)
        operation = capture["report"]["request"]["operation_id"]
        require(operation not in used, "Reused operation")
        used.add(operation)
    require(
        isinstance(text, str) and text.strip() and len(text) <= plan.max_chars,
        "Outside reading budget",
    )
    check_timing(plan, capture, calls, assigned, datetime.now(UTC), product)
    for item, call in zip(wire, calls, strict=True):
        req = json.loads(item["request"], object_pairs_hook=strict_object)
        reply = item["reply"]
        (choice,) = reply["choices"]
        require(
            call["status"] == "received"
            and call["provider_id"] == reply["id"]
            and call["model"] == req["model"] == reply["model"] == plan.model
            and call["model_revision"] == reply.get("model_version") == plan.model_revision
            and choice["finish_reason"] == "stop"
            and ("stop" not in call or call["stop"] == "stop")
            and choice["message"]["role"] == "assistant"
            and call["input_hash"] == digest(item["request"].encode())
            and call["answer_hash"] == digest(choice["message"]["content"]),
            "Missing, stale or inconsistent receipt",
        )
        for key in ("id", "provider_id"):
            token = call[key]
            require(
                isinstance(token, str) and token.strip() and token not in used, "Reused receipt"
            )
            used.add(token)
        require(
            set(req)
            <= {
                "model",
                "messages",
                "stream",
                "response_format",
                "max_tokens",
                "thinking",
                "temperature",
                "reasoning_effort",
            }
            and req.get("stream", False) is False
            and len(req["messages"]) == 2
            and [m["role"] for m in req["messages"]] == ["system", "user"]
            and all(set(m) == {"role", "content"} for m in req["messages"])
            and (
                req.get("thinking") == {"type": "enabled"}
                and req.get("reasoning_effort") == "high"
                and "temperature" not in req
                if plan.thinking
                else req.get("thinking") == {"type": "disabled"}
                and type(req.get("temperature")) in (int, float)
                and req["temperature"] == 0
                and "reasoning_effort" not in req
            ),
            "Different sampling or session settings",
        )
        tokens, amount = metering(plan, item, req, call, product)
        total += tokens
        cost += amount
    if product:
        usage = capture["report"]["usage"]
        require(
            all(
                type(usage[field]) is int
                for field in (
                    "calls",
                    "unknown",
                    "input_tokens",
                    "output_tokens",
                    "remaining_tokens",
                )
            )
            and usage["remaining_tokens"] == plan.max_tokens - total,
            "Invalid product usage",
        )
        check_price(usage["reserved_or_spent_cny"], cost)
    require(total <= plan.max_tokens and cost * 1_000_000 <= plan.max_micro_cny, "Over budget")
    return text, {
        "tokens": total,
        "cny_upper": str(cost),
        "elapsed_ms": capture["elapsed_ms"],
        "calls": len(wire),
    }


def intake(folder, plan, ticket):
    require(
        digest(plan.model_dump()) == ticket["plan"]
        and set(ticket["labels"]) == set(ARMS)
        and len(set(ticket["labels"].values())) == len(ARMS),
        "Changed plan or duplicate assignment",
    )
    used = set()
    products = {}
    ledger = {}
    packets = []
    for arm in ARMS:
        file = folder / (arm + ".json")
        if not file.exists():
            ledger[arm] = {"status": "untested"}
            continue
        try:
            raw = file.read_bytes()
            capture = json.loads(raw.decode("utf-8"), object_pairs_hook=strict_object)
            require(isinstance(capture, dict), "Invalid recording")
            fingerprint = digest(capture)
            if capture.get("status") in {"failed", "blocked"}:
                require(
                    set(capture) == {"status", "reason"}
                    and isinstance(capture.get("reason"), str)
                    and capture["reason"].strip(),
                    "Failure requires evidence",
                )
                ledger[arm] = {**capture, "capture": fingerprint}
                continue
            if arm != "direct" and capture["report"]["status"] != "complete":
                ledger[arm] = {
                    "status": "failed",
                    "reason": "Incomplete report",
                    "capture": fingerprint,
                }
                continue
            trial_ids = used.copy()
            text, usage = independent(plan, capture, arm, ticket, trial_ids)
            used = trial_ids
            if arm != "direct":
                products[arm] = capture
        except RuntimeError as exc:
            ledger[arm] = {"status": "excluded", "reason": str(exc), "recording": digest(raw)}
            continue
        except (
            ValueError,
            TypeError,
            IndexError,
            KeyError,
            ArithmeticError,
            RecursionError,
        ) as exc:
            ledger[arm] = {
                "status": "excluded",
                "recording": digest(raw),
                "reason": f"Malformed recording ({type(exc).__name__})",
            }
            continue
        label = ticket["labels"][arm]
        packets.append({"label": label, "text": text})
        ledger[arm] = {
            "status": "awaiting_review",
            "label": label,
            "usage": usage,
            "packet": digest(packets[-1]),
            "capture": fingerprint,
        }
    for arm, other in (("current", "candidate"), ("candidate", "current")):
        if arm in products and other in products:
            try:
                verify_previous(products[arm], products[other])
            except RuntimeError as exc:
                row = ledger[arm]
                packets = [p for p in packets if p["label"] != row["label"]]
                ledger[arm] = {"status": "excluded", "reason": str(exc), "capture": row["capture"]}
    require(set(ledger) == set(ARMS), "Unreconciled assignments")
    return ledger, packets


def anonymize(folder, seal):
    plan, ticket, _ = load_assignment(folder, seal)
    ledger, packets = intake(folder, plan, ticket)
    # Freeze generated random labels before seeing the reports. Their independent
    # order can then be checked again without trusting a mutable singles list.
    packets.sort(key=lambda p: p["label"])
    save(folder / "ledger.json", ledger)
    save(folder / "singles.json", [p["label"] for p in packets])
    for packet in packets:
        save(folder / (packet["label"] + ".json"), packet)
    return Counter(v["status"] for v in ledger.values())


class Impression(Form):
    label: Text
    keep: Text
    revisit: Text
    priority: Text
    loss: Text


class Firsts(Form):
    author: Text
    impressions: list[Impression]


class Assessment(Form):
    label: Text
    discovery: Literal["first", "question", "supplement", "missed", "uncertain"]
    protected: bool
    misled: bool
    checked_seconds: Count
    evidence: Text


class Preference(Form):
    pair: list[Text] = Field(min_length=2, max_length=2)
    winner: Text
    reason: Text


class Return(Form):
    author: Text
    editor: Text
    assessments: list[Assessment]
    comparisons: list[Preference]


def verify_packets(folder, plan, ticket):
    ledger = read(folder / "ledger.json")
    verified, _ = intake(folder, plan, ticket)
    require(digest(ledger) == digest(verified), "Receipt or usage changed after intake")
    singles = read(folder / "singles.json")
    require(set(ledger) == set(ARMS), "Corrupt ledger")
    expected = set()
    for arm, row in ledger.items():
        if row["status"] == "awaiting_review":
            label = ticket["labels"][arm]
            expected.add(label)
            require(
                row["label"] == label
                and digest(read(folder / (label + ".json"))) == row["packet"]
                and digest(read(folder / (arm + ".json"))) == row["capture"],
                "Report, capture or label changed",
            )
    require(singles == sorted(expected), "Unexpected packet or reading order")
    return ledger, expected


def firsts(folder, seal):
    plan, ticket, editor = load_assignment(folder, seal)
    _, packets = verify_packets(folder, plan, ticket)
    form = Firsts.model_validate(read(folder / "firsts.json"))
    labels = [row.label for row in form.impressions]
    require(
        form.author != editor and set(labels) <= packets and labels == sorted(set(labels)),
        "Missing independence or duplicate/foreign/out-of-order label",
    )
    pairs = []
    for i, left in enumerate(labels):
        for right in labels[i + 1 :]:
            pair = [left, right]
            secrets.SystemRandom().shuffle(pair)
            pairs.append(pair)
    secrets.SystemRandom().shuffle(pairs)
    # Only after recording unaided impressions may the coordinator open evidence and comparisons.
    save(folder / "comparisons.json", pairs)
    return digest([seal, form.model_dump(), pairs, read(folder / "ledger.json")])


def tally(folder, seal, first_seal):
    plan, ticket, editor = load_assignment(folder, seal)
    ledger, _ = verify_packets(folder, plan, ticket)
    impressions = Firsts.model_validate(read(folder / "firsts.json"))
    pairs = read(folder / "comparisons.json")
    require(
        digest([seal, impressions.model_dump(), pairs, ledger]) == first_seal,
        "Singles changed after comparison",
    )
    results = Return.model_validate(read(folder / "return.json"))
    require(
        results.author == impressions.author and results.editor == editor,
        "Missing independent sign-off",
    )
    submitted = {r.label for r in impressions.impressions}
    by_label = {r.label: r for r in results.assessments}
    require(
        len(by_label) == len(results.assessments) and by_label.keys() <= submitted,
        "Duplicate or unassigned assessment",
    )
    mapping = {v: k for k, v in ticket["labels"].items()}
    for label, assessment in by_label.items():
        row = ledger[mapping[label]]
        row["assessment"] = assessment.model_dump()
        row["status"] = "returned"
    outcomes = []
    for pair in pairs:
        votes = [v for v in results.comparisons if v.pair == pair]
        if not votes:
            outcomes.append({"pair": [mapping[k] for k in pair], "winner": "unrated"})
            continue
        (vote,) = votes
        require(
            set(pair) <= by_label.keys() and vote.winner in [*pair, "tie", "uncertain"],
            "Unassigned vote or missing assessment",
        )
        outcomes.append(
            {
                "pair": [mapping[k] for k in pair],
                "winner": mapping.get(vote.winner, vote.winner),
                "reason": vote.reason,
            }
        )
    require(sum("reason" in o for o in outcomes) == len(results.comparisons), "Foreign pair")
    save(
        folder / "results.json",
        {
            "source": plan.source,
            "assigned": len(ARMS),
            "arms": ledger,
            "pairs": outcomes,
            "browser": "not_verified",
        },
    )
    return Counter(v["status"] for v in ledger.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["freeze", "anonymize", "firsts", "tally"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("seals", nargs="*")
    args = parser.parse_args()
    stages = {
        "freeze": (freeze, 0),
        "anonymize": (anonymize, 1),
        "firsts": (firsts, 1),
        "tally": (tally, 2),
    }
    run, n = stages[args.stage]
    if len(args.seals) != n:
        parser.error(f"Expected {n} seal(s)")
    try:
        print(run(args.folder, *args.seals))
    except ValidationError as exc:
        fields = [e["loc"] for e in exc.errors(include_input=False)]
        parser.error(f"Invalid form fields: {fields}")
    except RuntimeError as exc:
        parser.error(str(exc))
    except (ValueError, TypeError, KeyError, IndexError, ArithmeticError) as exc:
        parser.error(f"Invalid input in {args.stage} ({type(exc).__name__})")


if __name__ == "__main__":
    main()
