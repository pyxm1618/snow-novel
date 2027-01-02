"""Replay a single independent chapter reading from recorded answers, without a job or gateway."""

import asyncio
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException

from app.editorial import assessment, first_read, publication
from app.editorial.author_prose import check_report, unsafe_prose
from app.editorial.contracts import Review, ReviewRequest
from app.editorial.editions import effective_task, public_front
from app.editorial.gateway import UnknownUsage, parse_receipt, serialize
from app.editorial.policy import REVIEW_TEMPLATE, ModelBlocked, ModelFailure, Rate, packed
from app.editorial.preflight import fixed_requests
from app.editorial.reading import assemble
from app.editorial.session import Session, instruction
from benchmarks.exercise import require


def same(actual, expected, section):
    # JSONB orders object keys differently. Preserve array order and distinguish booleans from ints.
    require(
        json.dumps(actual, sort_keys=True, allow_nan=False)
        == json.dumps(expected, sort_keys=True, allow_nan=False),
        f"Inconsistent {section}",
    )


def evidence_time(value):
    # fromisoformat silently truncates fractional seconds beyond microseconds.
    require(
        isinstance(value, str) and not re.search(r"[.,]\d{7}", value),
        "Missing or unsupported timestamp precision",
    )
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        raise RuntimeError("Malformed evidence timestamp") from None
    require(at.tzinfo is not None, "Evidence timestamp requires a time zone")
    return at


def first_publication(capture):
    # Replay verifies the complete stage sequence. Only a standalone first edition qualifies.
    events = capture["trace"].get("events")
    require(
        isinstance(events, list) and events and all(isinstance(event, dict) for event in events),
        "Missing or malformed publication evidence",
    )
    publication_events = [event for event in events if event.get("stage") == "published"]
    revision = capture["report"].get("report_revision")
    require(
        len(publication_events) == 1
        and publication_events[0] is events[-1]
        and type(revision) is int
        and revision == 1
        and type(events[-1].get("report_revision")) is int
        and events[-1]["report_revision"] == revision,
        "Inconsistent first publication",
    )
    return evidence_time(events[-1].get("at"))


def task(plan, capture, chapter):
    return bound_task(plan, capture, chapter, complete=True)


def held_task(plan, capture, chapter):
    """Diagnostic scope only. Never use this to admit a complete quality sample."""
    require(
        capture["report"]["status"] == "partial" and bool(capture["report"]["gaps"]),
        "Expected a held partial first report",
    )
    return bound_task(plan, capture, chapter, complete=False)


def bound_task(plan, capture, chapter, *, complete):
    report, trace = capture["report"], capture["trace"]
    same(report, Review.model_validate(report).model_dump(mode="json"), "public report")
    req = ReviewRequest.model_validate(report["request"])
    same(report["request"], req.model_dump(mode="json"), "request")
    require(
        report["stage"] == "published"
        and report["error"] is None
        and report["parent_id"] is report["parent_revision"] is None
        and report["model"] == plan.model == "deepseek-flash"
        and req.allow_model
        and not req.allow_pro
        and req.volume_id is req.end_chapter_id is None
        and req.revision is not None
        and req.memory_version is not None
        and all(
            report[k] == report["request"][k]
            for k in ("scope", "mode", "chapter_id", "version", "revision", "memory_version")
        )
        and (not report["gaps"] if complete else bool(report["gaps"]))
        and not report["feedback"]
        and trace["comparisons"] == []
        and type(trace["catalog_version"]) is int
        and trace["catalog_version"] >= 0,
        "Not a complete, independent review of the requested edition",
    )
    for field in ("revision", "memory_version"):
        same(trace[field], report[field], field)
    for p in chapter["paragraphs"]:
        require(
            isinstance(p["id"], str) and str(UUID(p["id"])) == p["id"], "Invalid paragraph identity"
        )
    chapter = {**chapter, "volume_id": None}
    catalog = {"chapters": [chapter], "profile": {}, "profile_version": trace["profile_version"]}
    settings = trace["reports"][0]["settings"]
    # The persisted request contains resolved values even if a book default was used.
    explicit = dict(report["request"])
    if settings["criteria_source"] == "book":
        explicit.pop("criteria")
    if settings["goal_source"] == "book":
        catalog["profile"]["goal"] = explicit.pop("goal")
    _, expected = effective_task(ReviewRequest.model_validate(explicit), catalog)
    same(settings, expected, "effective task")
    same(trace["profile_version"], report["settings"]["profile_version"], "profile version")
    return req, catalog, assemble(req, catalog, [chapter], {})


class Replay:
    """Consume one recorded step at a time. No model, persistence or access to other runs."""

    window = Session.window

    def __init__(self, plan, capture, request, catalog):
        trace = capture["trace"]
        self.run_id = capture["report"]["run_id"]
        self.request, self.catalog = request, catalog
        # This replay cannot query other editions. Check any stability entry separately below.
        self.state = {"kind": "replay", "settings": trace["reports"][0]["settings"]}
        self.first_review = capture["report"].get("kind") == "review" and request.mode == "full"
        budget = trace["budget"]
        self.rate = Rate(
            alias=plan.model,
            thinking=plan.thinking,
            input_cny_per_million=plan.input_cny_per_million,
            output_cny_per_million=plan.output_cny_per_million,
            output_tokens=budget["output_reserve"],
            context_tokens=budget["input_limit"] + budget["output_reserve"] + 1024,
            tokenizer_bound_checked=False,
        )
        self.policy = trace["calls"][0]["settings"]
        require(re.fullmatch("[0-9a-f]{64}", self.policy), "Invalid policy reference")
        self.calls = iter(zip(trace["calls"], capture["wire"], strict=True))
        self.target = trace["target"]
        self.records = {k: iter(trace[k + "s"]) for k in ("seal", "decision", "event")}
        self.dependencies = []
        self.at = evidence_time(capture["report"]["created_at"])
        self.stage = None
        self.seq = 2
        self.lower, self.upper = 1, 1024
        self.remaining = plan.max_tokens

    def advance(self, timestamp):
        at = evidence_time(timestamp)
        require(self.at <= at <= datetime.now(UTC), "Out-of-order product evidence")
        self.at = at

    def event(self, stage, **fields):
        if self.stage == stage:
            return
        self.stage = stage
        self.seq += 1
        event = next(self.records["event"], None)
        require(isinstance(event, dict), "Missing or malformed stage event")
        self.advance(event.get("at"))
        same(event, {"stage": stage, "seq": self.seq, "at": event["at"], **fields}, "stage event")

    async def invoke(self, route, stage, part, prompt, payload, schema):
        self.event(f"{route}.{stage}")
        pair = next(self.calls, None)
        require(pair is not None, "Missing product call")
        call, item = pair
        self.advance(call["started_at"])
        self.advance(call["finished_at"])
        key = f"{route}.{stage}.{part}"
        require(
            call["key"] == key
            and call["route"] == route
            and call["stage"] == stage
            and call["template"] == REVIEW_TEMPLATE
            and call["purpose"] == "review"
            and call["settings"] == self.policy
            and type(call["attempt"]) is int
            and call["attempt"] == 1
            and isinstance(call["id"], str)
            and str(UUID(call["id"])) == call["id"],
            "Wrong step, policy or repeated product attempt",
        )
        raw = serialize(self.rate, instruction(prompt, schema), payload)
        require(raw == item["request"].encode(), "Wire input differs from protocol replay")
        # The gateway may have a stricter operator bound than 1024. All calls must
        # admit the same integer bytes/token bound given their recorded lower limits.
        size = sum(len(m["content"].encode()) for m in json.loads(raw)["messages"])
        minimum = call["input_lower"]
        require(type(minimum) is int and minimum >= 2, "Missing tokenizer bound")
        self.lower = max(self.lower, (size + minimum - 1) // minimum)
        if minimum > 2:
            self.upper = min(self.upper, (size - 1) // (minimum - 1))
        require(self.lower <= self.upper, "Impossible tokenizer bound")
        require(len(raw) + 1024 + self.rate.output_tokens <= self.remaining, "Over token reserve")
        meta, answer = parse_receipt(packed(item["reply"]), self.rate, len(raw) + 1024, minimum)
        require(answer and call["stop"] == meta["stop"] == "stop", "Invalid reply")
        self.remaining -= meta["input_tokens"] + meta["output_tokens"]
        validated = schema.model_validate(answer)
        require(not unsafe_prose(validated.model_dump(exclude={"candidates"})), "Unsafe answer")
        return validated, call

    async def record(self, kind, key, payload):
        if kind == "plan":
            same(payload["target"], self.target, "frozen chapter")
            return
        if kind == "dependency":
            self.dependencies.append(payload)
            return
        row = next(self.records[kind], None)
        require(row is not None, f"Missing {kind}")
        if kind == "seal":
            self.advance(row["recorded_at"])
            payload = {**payload, "recorded_at": row["recorded_at"]}
        same(row, payload, kind)

    async def progress(self, route, completed):
        require(
            completed == 1 and route in first_read.routes_for(self), "Unexpected reading window"
        )

    async def replay(self, trace, scope):
        result = await self.rebuild_report(trace, scope)
        require(not result["gaps"] and result["front"], "Replay produced no complete first screen")
        return result

    async def rebuild_report(self, trace, scope):
        """Recompute and verify the actual report, including a legitimately held
        report for engineering diagnostics. Admission still uses replay()."""
        batches, routes = await first_read.plan(self, scope)
        require(len(batches) == 1 and not scope.lead, "Expected one continuous reading")
        maxima = {}
        for stage, system, payload in fixed_requests(self, scope, batches, routes):
            size = len(serialize(self.rate, system, payload)) + 1024
            maxima[stage] = max(maxima.get(stage, 0), size)
        budget = {
            "fixed_input_upper": maxima,
            "input_limit": self.rate.input_limit,
            "output_reserve": self.rate.output_tokens,
        }
        if forecast := getattr(self, "fixed_resource_budget", None):
            budget = forecast(scope, batches, routes)
        same(trace["budget"], budget, "preflight")
        readings = [await first_read.read_route(self, scope, batches, route) for route in routes]
        if self.first_review:
            from app.editorial.first_review import first_review_lanes

            lanes = await first_review_lanes(self, scope, readings)
        else:
            lanes = []
            for reading in readings:
                await first_read.revisit_turns(self, scope, reading)
                lane = await assessment.evaluate(self, scope, reading)
                await assessment.score(self, lane, await publication.shortlist(self, lane))
                lanes.append(lane)
        result = await publication.publish(self, lanes, routes)
        self.event("published", report_revision=1)
        require(
            not list(self.calls) and all(not list(rows) for rows in self.records.values()),
            "Surplus steps or receipts",
        )
        self.check_history(trace["dependencies"], result["assessments"])
        public_front(result)
        check_report(result)
        return {
            **result,
            "source_run_id": self.run_id,
            "settings": self.state["settings"],
            "source_permissions": [
                {"purpose": "review", "allow_pro": False, "policy_ref": self.policy}
            ],
            "verification": "none",
        }

    def check_history(self, dependencies, assessments):
        if dependencies and dependencies[-1]["stage"] == "stability":
            prior = dependencies[-1]
            previous = prior["previous_run"]
            require(
                isinstance(previous, str)
                and str(UUID(previous)) == previous
                and previous != self.run_id,
                "Invalid prior run",
            )
            expected = []
            for row, grade in zip(prior["scores"], assessments, strict=True):
                old = row["old"]
                require(old is None or (type(old) is int and 1 <= old <= 10), "Invalid prior score")
                expected.append({"old": old, "id": grade["id"], "current": grade["score"]})
            self.dependencies.append(
                {
                    "stage": "stability",
                    "previous_run": previous,
                    "scores": expected,
                    "reversals": [],
                }
            )
        same(dependencies, self.dependencies, "dependencies")


def verify_product(plan, capture, chapter):
    try:
        req, catalog, scope = task(plan, capture, chapter)
        trace = capture["trace"]
        session = Replay(plan, capture, req, catalog)
        # The CLI is synchronous and is also called from running async test clients.
        with ThreadPoolExecutor(max_workers=1) as executor:
            expected = executor.submit(asyncio.run, session.replay(trace, scope)).result()
        same(trace["reports"], [expected], "published report")
        public = capture["report"]
        same(
            {k: public[k] for k in expected if k in Review.model_fields},
            {k: v for k, v in expected.items() if k in Review.model_fields},
            "public output",
        )
    except (ModelBlocked, ModelFailure, UnknownUsage, HTTPException) as exc:
        raise RuntimeError(f"Product replay rejected ({type(exc).__name__})") from None


def verify_previous(current, other):
    """When both runs are available, check the same-task dependency against its source."""
    report, trace = current["report"], current["trace"]
    prior, prior_trace = other["report"], other["trace"]
    same_task = (
        (report["revision"], report["memory_version"])
        == (prior["revision"], prior["memory_version"])
        and trace["calls"][0]["settings"] == prior_trace["calls"][0]["settings"]
        and publication.same_conditions(report["request"])
        == publication.same_conditions(prior["request"])
    )
    published = first_publication(other)
    history = next((row for row in trace["dependencies"] if row["stage"] == "stability"), None)
    if history and history["previous_run"] == prior["run_id"]:
        ranking = next(c for c in trace["calls"] if c["route"] == "joint")
        require(
            same_task and published <= evidence_time(ranking["started_at"]),
            "Inconsistent previous run",
        )
        grades = {a["id"]: a["score"] for a in prior["assessments"]}
        for row in history["scores"]:
            require(row["old"] == grades.get(row["id"]), "Inconsistent previous score")
