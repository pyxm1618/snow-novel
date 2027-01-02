"""Audit recorded HTTP exchanges against the public API. No calls or regrading."""

import json

from app.editorial.policy import ReturnedAnswerRejected, digest, once_step
from benchmarks.exercise import check_quotes, require


def response_content(reply, *, metadata_only=False):
    choices = reply.get("choices", [])
    msg = choices[0].get("message") if len(choices) == 1 else None
    # Old metadata inspection fixtures supplied content but not the message
    # role. Only that explicitly unverified path permits its absence, never
    # a different role or a failed/actual replay receipt.
    permitted = isinstance(msg, dict) and (
        msg.get("role") == "assistant" or (metadata_only and "role" not in msg)
    )
    content = msg.get("content") if permitted else None
    return content if isinstance(content, str) else None


def optional_rejections(trace, *, metadata_only=False):
    """Known returned failures must be uniquely sealed in the actual record."""
    if metadata_only and "seals" not in trace:
        # The historical metadata-only schema has no stage ledger. This
        # supplies NO rejected-return evidence: invalid calls still fail.
        return {}
    require(isinstance(trace.get("seals"), list), "Missing or invalid actual stage seals")
    rejected = {}
    for seal in trace["seals"]:
        if seal.get("stage") not in {"first_revision_result", "first_omission"}:
            continue
        proof = seal.get("rejected_return")
        if proof is None:
            continue
        identity = proof["receipt"]
        require(identity not in rejected and seal["status"] ==
                ("held" if seal["stage"] == "first_revision_result" else "reply_rejected"),
                "Invalid rejected-return disposition")
        rejected[identity] = proof
    return rejected


def exchanges(report, trace, wire, *, allow_optional_rejections=False, metadata_only=False):
    """Join by provider receipt, never by answer similarity or an assumed order."""
    calls = trace["calls"]
    receipts = {c["provider_id"]: c for c in calls}
    require(
        0 < len(receipts) == len(calls) == len(wire) == report["usage"]["calls"]
        and len({c["id"] for c in calls}) == len(calls)
        and all(trace[k] == report[k] for k in ("revision", "memory_version"))
        and not report["usage"]["unknown"],
        "Run identity or receipt count mismatch",
    )
    for field in ("input_tokens", "output_tokens"):
        require(
            sum(c[field] for c in calls) == report["usage"][field],
            "Usage differs between trace and report",
        )
    result = []
    rejections = optional_rejections(trace, metadata_only=metadata_only) if allow_optional_rejections else {}
    for item in wire:
        raw, reply = item["request"], item["reply"]
        call = receipts.pop(reply["id"], None)
        request = json.loads(raw)
        require(call is not None, "Unknown provider receipt")
        failure = rejections.pop(call["id"], None)
        answer = response_content(reply, metadata_only=metadata_only and failure is None and call["status"] == "received")
        if failure:
            require(
                once_step(call["key"]) and failure["kind"] in {"invalid_return", "admission_rejected"}
                and call["status"] == ("invalid" if failure["kind"] == "invalid_return" else "received")
                and (failure["kind"] != "admission_rejected" or answer is not None)
                and failure == ReturnedAnswerRejected(call, failure["kind"], "").proof,
                "Unbound optional rejection proof",
            )
        require(
            (failure is not None or call["status"] == "received" and answer is not None)
            and call["model"] == request["model"] == reply["model"]
            and call["model_revision"] == reply.get("model_version")
            and call["input_hash"] == digest(raw.encode())
            and call["answer_hash"] == (digest(answer) if answer is not None else None)
            and call["input_tokens"] == reply["usage"]["prompt_tokens"]
            and call["output_tokens"] == reply["usage"]["completion_tokens"],
            "Request, output or provider receipt mismatch",
        )
        result.append((call, json.loads(request["messages"][1]["content"]), None if failure else json.loads(answer)))
    require(not rejections, "Optional rejection without returned receipt")
    return result


def blind_reads(chapter, report, trace, wire, forbidden, expected_routes):
    """A single short, independently clipped chapter. Exact core and seal per lane."""
    core = []
    anchors = []
    for i, p in enumerate(chapter["paragraphs"], 1):
        ref = f"p{i}"
        sep = "" if i == 1 else "\n"
        core.append({"ref": ref, "start": 0, "sep": sep, "text": p["text"]})
        anchors.append(
            {
                "chapter_id": chapter["id"],
                "version": chapter["version"],
                "paragraph_id": p["id"],
                "ref": ref,
                "start": 0,
                "end": len(p["text"]),
                "hash": digest([sep, p["text"]]),
            }
        )
    require(trace["target"] == anchors and trace["context"] == [chapter["id"]], "Wrong cutoff")
    require(
        len(report["coverage"]) == len(expected_routes)
        and {c["route"] for c in report["coverage"]} == set(expected_routes)
        and all(c["total"] == c["completed"] == 1 and not c["missing"] for c in report["coverage"]),
        "Uncovered lane",
    )
    sealed = [s for s in trace["seals"] if s["stage"] == "read"]
    hashes = {}
    seen = exchanges(report, trace, wire)
    allowed = {p["ref"]: p["text"] for p in core}
    for pos, (call, inputs, _) in enumerate(seen):
        require(all(word not in str(inputs) for word in forbidden), "Future text visible")
        for field in ("core", "sources", "carry"):
            for part in inputs.get(field, []):
                require(
                    part["ref"] in allowed
                    and part["start"] >= 0
                    and allowed[part["ref"]].startswith(part["text"], part["start"]),
                    "Non-target text entered a later call",
                )
        if call["stage"] != "read":
            continue
        route = call["route"]
        matching = [s for s in sealed if s["route"] == route]
        require(
            pos < len(expected_routes)
            and route not in hashes
            and inputs == {"core": core, "carry": [], "notes": []}
            and len(matching) == 1
            and matching[0]["receipt"] == call["id"]
            and matching[0]["input_ref"] == call["input_hash"]
            and matching[0]["core_ranges"] == anchors,
            "Blind input or coverage receipt mismatch",
        )
        hashes[route] = call["input_hash"]
    require(set(hashes) == set(expected_routes), "Not all lanes read the assigned chapter")
    return hashes


def check_original(finding, item):
    for key in (
        "judgment",
        "effect",
        "condition",
        "priority_reason",
        "cost",
        "kind",
        "direction",
        "alternative",
        "dimension",
    ):
        require(item[key].strip() and item[key] == finding[key], f"Original changed: {key}")
    for raw, bound in zip(item["evidence"], finding["evidence"], strict=True):
        require(
            raw["quote"] == bound["quote"]
            and (raw.get("start") is None or raw["start"] == bound["start"]),
            "Evidence changed",
        )


def audit_front(chapter, report, trace, wire, assigned, *, accepted_revisions=None, accepted_omissions=None,
                allow_optional_rejections=False):
    """Trace each injected candidate. This checks preservation, not literary merit."""
    decisions = {d["id"]: d for d in trace["decisions"]}
    findings = {f["id"]: f for f in report["findings"]}
    front = {f["id"]: f for f in report["front"]}
    require(len(trace["decisions"]) == len(decisions), "Duplicated disposition")
    require(len(report["findings"]) == len(findings), "Duplicated finding")
    require(
        list(front) == report["first_screen"] and len(front) == len(report["front"]),
        "First screen was elided, reordered or repeated",
    )
    expected_ids = set()
    kept = set()
    observed = {}
    for call, inputs, answer in exchanges(report, trace, wire, allow_optional_rejections=allow_optional_rejections):
        if call["stage"] not in {"draft", "cross_draft"}:
            continue
        for n, item in enumerate(answer["candidates"], 1):
            route = call["route"]
            identity = f"{route}.{call['id']}.{n}"
            expected_ids.add(identity)
            decision = decisions[identity]
            require(decision["reason"].strip(), "Unexplained disposition")
            observed[(route, n)] = decision["status"]
            if decision["status"] == "failed":
                require(identity not in findings, "Failed quote survived")
                continue
            finding = findings[identity]
            if decision["status"] in {"pending", "withdrawn"}:
                require(
                    finding["status"] == decision["status"] and identity not in front,
                    "Pending or withdrawn finding published",
                )
                continue
            require(
                decision["where"] == "first"
                and finding["status"] == "verified"
                and finding["route"] == route
                and decision["original_receipt"] == call["id"],
                "Primary finding demoted or unverified",
            )
            kept.add(identity)
            public = front[identity]
            check_original(finding, (accepted_revisions or {}).get(identity, item))
            for key in ("judgment", "condition", "priority_reason", "effect", "cost"):
                require(
                    finding[key] == public[key],
                    f"First screen changed {key}",
                )
            for field in ("evidence", "counter"):
                for loc, quote in zip(item[field], finding[field], strict=True):
                    p = chapter["paragraphs"][int(loc["ref"][1:]) - 1]
                    require(
                        loc["quote"] == quote["quote"]
                        and quote["paragraph_id"] == p["id"]
                        and quote["start"] == loc["start"]
                        and any(
                            r["ref"] == loc["ref"] and r["text"] == p["text"]
                            for r in inputs["core"]
                        ),
                        "Misplaced quotation",
                    )
            require(public["quote"] == finding["evidence"][0]["quote"], "Wrong front quote")
    # Omission attempts stay outside the original active-discovery denominator.
    # Only the source-audited, independently admitted addition is another final ID.
    for identity, item in (accepted_omissions or {}).items():
        require(identity not in expected_ids and identity in findings and identity in decisions,
                "Supplement reused or lost an original identity")
        expected_ids.add(identity)
        finding, decision = findings[identity], decisions[identity]
        check_original(finding, item)
        require(decision["status"] in {"kept", "pending", "withdrawn"}, "Illegal supplemental disposition")
        if identity in front:
            require(finding["status"] == "verified" and decision["where"] == "first",
                    "Unverified supplement reached first screen")
            for key in ("judgment", "condition", "priority_reason", "effect", "cost"):
                require(finding[key] == front[identity][key], f"Supplement first screen changed {key}")
            require(front[identity]["quote"] == finding["evidence"][0]["quote"], "Wrong supplement quote")
            kept.add(identity)
    require(
        observed == assigned
        and set(decisions) == expected_ids
        and kept == set(front)
        and set(findings) == {i for i in expected_ids if decisions[i]["status"] != "failed"},
        "Candidate loss, addition or unexpected handling",
    )
    require(check_quotes(report["findings"], {chapter["id"]: chapter}) > 0, "Missing evidence")
    return len(kept)


def fault_disposition(report, trace):
    """A corrected first answer is still a first-answer failure."""
    (receipt,) = [
        c["id"] for c in trace["calls"] if c["route"] == "commercial" and c["stage"] == "draft"
    ]
    identity = f"commercial.{receipt}.1"
    (disposition,) = [d for d in trace["decisions"] if d["id"] == identity]
    if disposition["status"] != "kept":
        require(
            disposition["status"] in {"failed", "pending", "withdrawn"}
            and disposition["reason"].strip()
            and identity not in report["first_screen"]
            and not any(
                identity in a["finding_ids"] and a["score"] is not None
                for a in report["assessments"]
            ),
            "Misread was neither rejected nor accounted for",
        )
    return disposition["status"]
