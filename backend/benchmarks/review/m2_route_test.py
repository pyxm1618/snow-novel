"""Run the candidate's actual author route with explicit new-protocol controls.

Uses the unchanged M1 browser, optical capture and origin-only browser routing.
Reuses the M1 synthetic manuscript and initial draft, not its old check answers
as evidence for the additional M2 semantic audit. This is not a real author test.
"""

import asyncio
import json
import os
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import httpx

from app.editorial import gateway
from app.editorial.assessment import SEMANTIC_FIELDS, Checks
from app.editorial.evidence_projection import checked_projection
from app.editorial.placement_proof import HOLD_REASON
from app.editorial.policy import digest
from app.editorial.publication import GRADE_FACT_CONFLICT, GRADE_INSUFFICIENT
from benchmarks.review import blind, m2_evidence
from benchmarks.review import m1_route_test as m1
from benchmarks.review import replay as product_replay
from benchmarks.review.m1_ab import fixture_answer, unpack, validate_first_evidence
from benchmarks.review.m1_route_paint import verify_paint_artifacts
from benchmarks.review.m2_check_controls import source_table_control
from benchmarks.review.m2_evidence import EvidenceAudit, audit_front
from benchmarks.review.m2_read_controls import synthetic_read_checks
from benchmarks.review.m2_read_replay import ReadReplay
from benchmarks.review.m2_task_identity import (
    browser_binding,
    browser_task_plan,
    verify_task_identity,
)
from benchmarks.review.stimuli import BAR, SOUND

# These arms alter only the explicitly synthetic provider response. The
# candidate evaluator has no fixture-specific branches.
MIXED = {
    "mixed-counter-invalid": ("counter", "invalid"),
    "mixed-invalid-counter": ("invalid", "counter"),
    "mixed-support-invalid": ("support", "invalid"),
    "mixed-support-counter": ("support", "counter"),
    "mixed-counter-support": ("counter", "support"),
}


# Explicit judgments on the fixed public fixture only. These are controlled
# responses, not a semantic verifier for arbitrary model output or real prose.
PLACEMENT_REASON = "直接改变门前的期待"
PLACEMENT_BASES = {
    "literary": ("priority_reason", "这次犹豫决定下一声咳嗽听来像威胁还是回应", BAR),
    "commercial": ("effect", "给出有人却不点明是谁，读者会等阿梨的反应", SOUND),
}


def synthetic_placement_reply(inputs, control):
    """Answer the actual independent-stage request; never skip it or invent a source."""
    reviews = []
    for row in inputs["placements"]:
        entry = row["entry"]
        reason = row["reason"]
        review = {
            "id": row["id"],
            "reason_hash": row["reason_hash"],
            "coverage": "incomplete",
            "verdict": "pending",
            "segments": [],
        }
        choice = PLACEMENT_BASES.get(entry["route"])
        if (
            choice is not None
            and entry["id"] == row["id"]
            and row["reason_hash"] == digest(reason)
            and reason == PLACEMENT_REASON
            and row["destination"] == "first"
        ):
            field, value, quote = choice
            sources = [source for source in entry["reason_sources"] if source["quote"] == quote]
            if entry[field] == value and len(sources) == 1:
                source = sources[0]
                review.update(
                    coverage="complete",
                    verdict="supported",
                    segments=[
                        {
                            "start": 0,
                            "end": len(reason),
                            "text": reason,
                            "role": "evaluation",
                            "field": field,
                            "relation": "equivalent",
                            "sources": [
                                {
                                    "source_id": source["source_id"],
                                    # Explicit negative independent witness: same actual
                                    # source and claim but deliberately wrong offset.
                                    "start": int(
                                        control == "hold-placement"
                                        and entry["route"] == "commercial"
                                    ),
                                    "quote": quote,
                                }
                            ],
                        }
                    ],
                )
        reviews.append(review)
    return {"reviews": reviews}


def candidate_reply(schema, inputs, system, control):
    if schema == "PlacementAudit":
        return synthetic_placement_reply(inputs, control)
    result = fixture_answer(
        schema, inputs, system, os.environ.get("SNOW_M1_OMIT_INSPECTIONS") == "1"
    )
    if schema == "ProbeList" and "read_units" in inputs:
        result["read_checks"] = synthetic_read_checks(inputs)
    if schema == "Draft" and control in {"augment-evidence", "augment-multi-source"}:
        for item in result["candidates"]:
            if item["evidence"][0]["quote"] == BAR:
                item["effect"] = "门外有人轻轻咳了一声，落闩后的停手让戒备和期待同时可见"
    if schema == "Draft" and control in MIXED and "文学编辑。" in system:
        for item in result["candidates"]:
            item["effect"] = "门外无人咳嗽；阿梨的迟疑使重逢停顿；听到咳声形成声响反差。"
    if schema == "Checks":
        for item, check in zip(inputs["candidates"], result["checks"], strict=True):
            fields = [
                {"field": name, "text": item[name], "coverage": "complete", "claims": []}
                for name in SEMANTIC_FIELDS
            ]
            for premise in item["premises"]:
                index = item["evidence_ids"].index(premise["source"])
                claim = {
                    "assertion": item["judgment"],
                    "fact": {k: v for k, v in premise.items() if k != "source"},
                    "relation": "supported",
                    "sources": [item["evidence"][index]],
                }
                if control == "hold-fact" and item["id"].startswith("literary."):
                    claim.update(relation="unresolved", sources=[])
                fields[0]["claims"].append(claim)
            if control in {"augment-evidence", "augment-multi-source"} and item["id"].startswith(
                "literary."
            ):
                fields[1]["claims"].append(
                    {
                        "assertion": SOUND.rstrip("。"),
                        "fact": {
                            "subject": "门外人",
                            "predicate": "发出",
                            "object": "咳声",
                            "time": "冬至",
                            "channel": "objective",
                            "positive": True,
                        },
                        "relation": "supported",
                        "sources": [{"ref": "p2", "quote": SOUND, "start": 0}],
                    }
                )
                if control == "augment-multi-source":
                    # Two distinct valid witnesses. The product stores both
                    # in finding.evidence but binds the fact to the first.
                    fields[1]["claims"][-1]["sources"].append(
                        {"ref": "p2", "quote": SOUND[4:-1], "start": 4}
                    )
            if control in MIXED and item["id"].startswith("literary."):
                counter = {
                    "assertion": "门外无人咳嗽",
                    "fact": {
                        "subject": "门外人",
                        "predicate": "发出",
                        "object": "咳声",
                        "time": "冬至",
                        "channel": "objective",
                        "positive": False,
                    },
                    "relation": "contradicted",
                    "sources": [{"ref": "p2", "quote": SOUND, "start": 0}],
                }
                invalid = {
                    "assertion": "阿梨的迟疑",
                    "fact": {
                        "subject": "阿梨",
                        "predicate": "迟疑",
                        "object": "重逢",
                        "time": "冬至",
                        "channel": "objective",
                        "positive": True,
                    },
                    "relation": "supported",
                    "sources": [{"ref": "p99", "quote": "并不在正文", "start": 0}],
                }
                support = {
                    **counter,
                    "assertion": "听到咳声",
                    "fact": {**counter["fact"], "positive": True},
                    "relation": "supported",
                }
                claims = {"counter": counter, "invalid": invalid, "support": support}
                fields[1]["claims"] = [claims[k] for k in MIXED[control]]
            check["semantic"] = {"fields": fields, "advice_consistent": True}
        result["checks"] = [source_table_control(check) for check in result["checks"]]
    if (
        schema == "Grading"
        and control == "hold-grade"
        and inputs["verified"][0]["id"].startswith("commercial.")
    ):
        for assessment in result["assessments"]:
            assessment["reason"] = "本项的分数不应超过四分。"
    if (
        schema == "Grading"
        and control == "hold-grade-fact"
        and inputs["verified"][0]["id"].startswith("commercial.")
    ):
        for grade in result["assessments"]:
            grade["reason"] = "门外始终无人发声，这段寂静把读者的期待留到了下一段。"
    if (
        schema == "Grading"
        and control == "hold-grade-quote"
        and inputs["verified"][0]["id"].startswith("commercial.")
    ):
        for grade in result["assessments"]:
            grade["reason"] = "原稿写的是“月光照在铜钥匙上”，这个细节让等待显得漫长。"
    if schema == "Selection":
        result["score_reviews"] = [
            {
                "grade_id": grade["id"],
                "audit": {
                    "text": grade["reason"],
                    "score": grade["score"],
                    "coverage": "complete",
                    "claims": [],
                },
                "opinion_id": item["id"],
                "verdict": "contradicted"
                if control == "hold-grade" and item["id"].startswith("commercial.")
                else "compatible",
                "reason": "受控评分上限与数值矛盾"
                if control == "hold-grade" and item["id"].startswith("commercial.")
                else "明确的离线正常对照",
            }
            for item in inputs["entries"]
            for grade in item["grades"]
        ]
        if control == "hold-grade-fact":
            packets = {p["id"]: p for p in inputs["entries"]}
            for review in result["score_reviews"]:
                if not review["grade_id"].startswith("commercial."):
                    continue
                source = packets[review["opinion_id"]]["reason_sources"][0]
                fact = {
                    "subject": "门外的人",
                    "predicate": "咳嗽",
                    "object": "一声",
                    "time": "门闩抽回当刻",
                    "channel": "objective",
                }
                review["audit"]["claims"] = [
                    {
                        "assertion": "门外始终无人发声",
                        "fact": {**fact, "positive": polarity},
                        "relation": "supported",
                        "sources": [
                            {"source_id": source["source_id"], "start": 0, "quote": source["quote"]}
                        ],
                    }
                    for polarity in (True, False)
                ]
    return result


def offline_gateway(monkeypatch, wire, _):
    control = os.environ.get("SNOW_M2_ROUTE_CONTROL", "normal")

    async def respond(request):
        assert str(request.url) == gateway.ENDPOINT
        raw = request.content.decode()
        body = json.loads(raw)
        system = body["messages"][0]["content"]
        schema = json.loads(system.split("\n")[-2])["title"]
        inputs = json.loads(body["messages"][1]["content"])
        answer = candidate_reply(schema, inputs, system, control)
        reply = {
            "id": str(uuid4()),
            "model": body["model"],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(answer, ensure_ascii=False),
                    },
                }
            ],
        }
        wire.append({"request": raw, "reply": reply})
        return httpx.Response(200, json=reply)

    monkeypatch.setattr(
        gateway,
        "httpx",
        SimpleNamespace(
            HTTPError=httpx.HTTPError,
            Timeout=httpx.Timeout,
            AsyncClient=lambda **kw: httpx.AsyncClient(
                transport=httpx.MockTransport(respond), **kw
            ),
        ),
    )
    monkeypatch.setattr(gateway, "api_key", lambda: "offline-placeholder-not-a-key")


def verify_placement_capture(capture, arm):
    """Correlate the independent request with the actual preceding Selection and seal."""
    trace, wire, report = (capture[k] for k in ("trace", "wire", "report"))
    calls = {call["provider_id"]: call for call in trace["calls"]}
    independent = []
    for index, item in enumerate(wire):
        schema, inputs, _, answer = unpack(item)
        if schema != "PlacementAudit":
            continue
        assert index > 0
        selection_schema, selection_inputs, _, selection = unpack(wire[index - 1])
        assert selection_schema == "Selection"
        call = calls[item["reply"]["id"]]
        previous = calls[wire[index - 1]["reply"]["id"]]
        assert call["stage"] == "placement_check" and call["status"] == "received"
        assert previous["stage"] == "priority" and previous["route"] == call["route"]
        assert previous["key"].split(".")[-2:] == call["key"].split(".")[-2:]
        (seal,) = [s for s in trace["seals"] if s.get("receipt") == previous["id"]]
        assert seal["placement_audit_receipt"] == call["id"]
        assert seal["placement_audit_hash"] == call["answer_hash"]
        entries = {entry["id"]: entry for entry in selection_inputs["entries"]}
        reasons = {row["id"]: row["reason"] for row in selection["placements"]}
        reviews = {row["id"]: row for row in answer["reviews"]}
        admissions = seal["placement_admissions"]
        projection = trace["reports"][0]["placement_projection"]
        assert len(reviews) == len(answer["reviews"]) == len(inputs["placements"])
        assert reviews.keys() == {row["id"] for row in inputs["placements"]}
        for row in inputs["placements"]:
            identity = row["id"]
            entry = entries[identity]
            assert row["entry"] == entry and row["reason"] == reasons[identity] == PLACEMENT_REASON
            assert row["reason_hash"] == reviews[identity]["reason_hash"] == digest(row["reason"])
            assert row["destination"] == ("first" if identity in selection["first"] else "details")
            proof = admissions[identity]
            public = projection[identity]
            assert public["destination"] == (
                "first" if identity in report["first_screen"] else "details"
            )
            if arm == "hold-placement" and entry["route"] == "commercial":
                assert proof["status"] != "bound" and public["status"] != "bound"
                assert public["public_reason"] == HOLD_REASON
            else:
                field, value, _ = PLACEMENT_BASES[entry["route"]]
                assert proof["status"] == public["status"] == "bound"
                assert proof["basis"] == [{"kind": "field", "field": field}]
                assert public["public_reason"] == entry[field] == value
        independent.append(
            {
                "selection_receipt": previous["id"],
                "placement_receipt": call["id"],
                "placement_answer_hash": call["answer_hash"],
                "input_hash": call["input_hash"],
                "input_tokens": call["input_tokens"],
                "output_tokens": call["output_tokens"],
                "admissions": admissions,
            }
        )
    # The fixed public fixture asks a fresh editorial reason for every actual
    # ranked opinion. A change that silently avoids the independent stage is
    # not a passing M2 capture.
    assert len(independent) == 1
    assert len(independent[0]["admissions"]) == len(report["first_screen"])
    return independent


def seal_first(out, wire, plan, control, _, *, created_book_id=None, on_identity_verified=None):
    """Official collector entry: preserve failure, never infer trust from a file."""
    trusted_raw_written = False

    def mark_identity_verified():
        nonlocal trusted_raw_written
        trusted_raw_written = True
        if on_identity_verified is not None:
            on_identity_verified()

    try:
        return _seal_first(out, wire, plan, control, created_book_id, mark_identity_verified)
    except Exception as exc:
        m1.save(
            out / "first-validation-failure.json",
            {
                "status": "failed",
                "anonymous_admission": False,
                "raw_first_sealed": trusted_raw_written,
                "raw_evidence_saved": (out / "raw-first-observation.json").is_file(),
                "identity_status": "exact_request_receipt_replay" if trusted_raw_written else "unverified_raw_only",
                "error_type": type(exc).__name__,
            },
        )
        raise


def _seal_first(out, wire, plan, control, created_book_id, on_identity_verified):
    api = blind.read(out / "api-first.json")
    report, trace, chapter = (api[k] for k in ("report", "trace", "chapter"))
    capture = {**api, "wire": list(wire)}
    # Acquisition and verification are separate. Preserve original evidence
    # before attempting any identity or product assertion. This acquisition
    # record can never authorize a follow-up, even if all hashes are valid.
    m1.save(out / "capture.json", capture)
    names = ("capture.json", "api-first.json", "viewport.json", "first-screen.png", "first-binding.json")
    observation = {
        "scope": "unverified_raw_diagnostic_only", "identity_verified": False,
        "artifacts": {name: sha256((out / name).read_bytes()).hexdigest() for name in names
                      if (out / name).is_file()},
        "missing": [name for name in names if not (out / name).is_file()],
    }
    m1.save(out / "raw-first-observation.json", observation)
    seen, hashes = validate_first_evidence(capture)
    arm = os.environ.get("SNOW_M2_ROUTE_CONTROL", "normal")
    screen = blind.read(out / "viewport.json")
    optical = verify_paint_artifacts(out, screen)
    controls = {"interaction_control": os.environ.get("SNOW_M1_INTERACTION_CONTROL"),
                "browser_fault": control and control["fault"]}
    binding = browser_binding(capture, screen, blind.read(out / "first-binding.json"), **controls)
    plan = browser_task_plan(plan, chapter, created_book_id=created_book_id)
    # Exact request/receipt reconstruction (including actual assignments,
    # raw response bytes and the real first publication) precedes any trusted
    # seal. A coherent plan/API metadata pair alone is never sufficient.
    identity = verify_task_identity(plan, capture, chapter, require_assignment=True)
    assert identity["scope"] == "assigned_task" and identity["verification"] == "exact_request_receipt_replay"
    identity["controls"] = controls
    m1.save(
        out / "raw-first-seal.json",
        {
            **binding,
            "task_identity": identity,
            "artifacts": {
                name: sha256((out / name).read_bytes()).hexdigest()
                for name in (
                    "capture.json",
                    "api-first.json",
                    "viewport.json",
                    "first-screen.png",
                    "first-binding.json",
                    "raw-first-observation.json",
                )
            },
            "scope": "identity-bound exact request/receipt replay, not expected behaviour or anonymous admission",
        },
    )
    if on_identity_verified is not None:
        on_identity_verified()
    for row in capture["wire"]:
        schema, inputs, system, answer = unpack(row)
        assert answer == candidate_reply(schema, inputs, system, arm)
    placement = verify_placement_capture(capture, arm)
    m1.save(out / "placement-check.json", placement)
    observations = m1.observe_view(report, screen, chapter, api["catalog"])
    expected = {
        ("literary", 1): "pending" if arm == "hold-fact" or arm in MIXED else "kept",
        ("commercial", 1): "kept",
    }
    # Check actual original candidates, their provenance, disposition, unchanged
    # original quotes, and front/API. A verified book-level score is not presumed.
    preserved = audit_front(chapter, report, trace, wire, expected, plan=plan, catalog=api["catalog"])
    if arm in MIXED:
        lit = next(f for f in report["findings"] if f["route"] == "literary")
        com = next(f for f in report["findings"] if f["route"] == "commercial")
        order = MIXED[arm]
        # Product buffers positive sources until the entire claim loop is clean;
        # counter witnesses already appended before interruption remain.
        counter_count = int("counter" in order and order[0] != "invalid")
        assert report["status"] == "partial" and lit["status"] == "pending"
        assert com["status"] == "verified" and report["first_screen"] == [com["id"]]
        assert len(lit["evidence"]) == 1 and len(lit["counter"]) == counter_count
        assert all(e["quote"] == SOUND for e in lit["counter"])
        results = {}
        for fault in ("unadmitted_support", "wrong_counter", "delete_original", "forged_verified"):
            changed = deepcopy(capture)
            f = next(i for i in changed["report"]["findings"] if i["id"] == lit["id"])
            known = next(i for i in changed["report"]["findings"] if i["id"] == com["id"])[
                "evidence"
            ][0]
            if fault == "unadmitted_support":
                f["evidence"].append(deepcopy(known))
            elif fault == "wrong_counter":
                f["counter"] = [] if counter_count else [deepcopy(known)]
            elif fault == "delete_original":
                f["evidence"] = []
            else:
                f["status"] = "verified"
            changed["trace"]["reports"][0]["findings"] = deepcopy(changed["report"]["findings"])
            try:
                # Direct candidate source validation (not merely expected-disposition
                # check or whole anonymous replay) rejects the manipulated capture.
                m2_evidence.EvidenceAudit(
                    chapter, changed["report"], changed["trace"], changed["wire"]
                ).verify(f)
            except RuntimeError, ValueError, KeyError, IndexError:
                results[fault] = "rejected"
            else:
                raise AssertionError(f"Invalid mixed evidence admitted: {fault}")
        m1.save(
            out / "mixed-check-controls.json",
            {
                "order": list(order),
                "receipt_count": len(seen),
                "status": report["status"],
                "literary_evidence": lit["evidence"],
                "literary_counter": lit["counter"],
                "commercial_status": com["status"],
                "negative": results,
            },
        )
    if arm in {"augment-evidence", "augment-multi-source"}:
        lit = next(f for f in report["findings"] if f["route"] == "literary")
        assert len(lit["evidence"]) == (3 if arm == "augment-multi-source" else 2)
        assert lit["evidence"][1]["quote"] == SOUND
        if arm == "augment-multi-source":
            assert lit["evidence"][2]["quote"] == SOUND[4:-1]
            assert trace["reports"][0]["basis"][lit["id"]]["facts"][-1]["source"] == 1
    if arm == "normal":
        # Retain exact original evidence and fact indices on a verified item,
        # but independently remove or invalidate its accepted semantic proof.
        # Rebind the mutated provider answer and seal so the source audit
        # fails the semantic prerequisite, not just a stale hash.
        checks = {}
        source_audit = EvidenceAudit(chapter, report, trace, capture["wire"])
        literary = next(f for f in report["findings"] if f["route"] == "literary")
        for fault in (
            "no_semantic",
            "incomplete_coverage",
            "unsupported",
            "unsafe",
            "wrong_goal",
            "wrong_premise",
        ):
            changed = deepcopy(capture)
            call = next(
                c
                for c in changed["trace"]["calls"]
                if c["stage"] == "check" and c["route"] == "literary"
            )
            row = next(w for w in changed["wire"] if w["reply"]["id"] == call["provider_id"])
            answer = json.loads(row["reply"]["choices"][0]["message"]["content"])
            check = next(c for c in answer["checks"] if c["id"] == literary["id"])
            if fault == "no_semantic":
                del check["semantic"]
                # This fixture has no joins. Retain a structurally legal
                # empty source table to test missing semantic coverage rather
                # than an unrelated unused-table violation.
                assert not check["joins"]
                check["source_table"] = []
            elif fault == "incomplete_coverage":
                check["semantic"]["fields"][0]["coverage"] = "incomplete"
            elif fault == "unsupported":
                check["support"] = False
            elif fault == "unsafe":
                check["safe"] = False
            elif fault == "wrong_goal":
                check["goal_matched"] = False
            else:
                check["premises"][0] = False
            content = json.dumps(answer, ensure_ascii=False)
            row["reply"]["choices"][0]["message"]["content"] = content
            call["answer_hash"] = digest(content)
            call["raw_wire_sha256"] = digest(content.encode())
            sealed = next(s for s in changed["trace"]["seals"] if s.get("receipt") == call["id"])
            inputs = json.loads(json.loads(row["request"])["messages"][1]["content"])
            visible = [
                *source_audit.spans(inputs["core"], core=True),
                *source_audit.spans(inputs["sources"]),
            ]
            sealed["raw_answer_hash"] = call["answer_hash"]
            sealed["checks"] = checked_projection(
                Checks.model_validate(answer), inputs["candidates"], visible
            )
            try:
                audit_front(chapter, changed["report"], changed["trace"], changed["wire"], expected)
            except RuntimeError as exc:
                assert str(exc) in {
                    "Verified finding lacks complete supported semantic check",
                    "Candidate did not survive actual check",
                }
                checks[fault] = "rejected"
            else:
                raise AssertionError(f"Missing verified semantic prerequisite accepted: {fault}")
        m1.save(out / "verified-semantic-negative-controls.json", checks)
    scored = [a for a in report["assessments"] if a["route"] == "commercial"]
    assert len(scored) == 1 and scored[0]["score"] == (
        None if arm in {"hold-grade", "hold-grade-fact", "hold-grade-quote"} else 7
    )
    literary = [a for a in report["assessments"] if a["route"] == "literary"]
    assert len(literary) == 2 and all(
        a["score"] == (None if arm == "hold-fact" or arm in MIXED else 7) for a in literary
    )
    # Candidate protocol is checked by the exact current implementation, not
    # by the old build. Full anonymous intake remains conditional on real input.
    replay = "not_applicable: controlled partial or withheld grade"
    if arm in {"hold-grade", "hold-grade-fact", "hold-grade-quote", "hold-placement"}:
        assert report["status"] == "partial" and len(report["first_screen"]) == 2
        if arm in {"hold-grade-fact", "hold-grade-quote"}:
            problem = GRADE_FACT_CONFLICT if arm == "hold-grade-fact" else GRADE_INSUFFICIENT
            marker = "门外始终无人发声" if arm == "hold-grade-fact" else "月光照在铜钥匙上"
            assert scored[0]["reason"] == problem
            assert marker not in str(report) and marker not in str(trace)
        if arm == "hold-placement":
            assert all(g["score"] == 7 for g in report["assessments"])
            assert any("排序理由" in gap for gap in report["gaps"])
        req, catalog, scope = product_replay.held_task(plan, capture, chapter)
        session = ReadReplay(plan, capture, req, catalog)
        with ThreadPoolExecutor(max_workers=1) as executor:
            expected = executor.submit(asyncio.run, session.rebuild_report(trace, scope)).result()
        assert not session.projections, "Unconsumed read projection"
        product_replay.same(trace["reports"], [expected], "held published report")
        try:
            m2_evidence.product_text(plan, capture)
        except RuntimeError as exc:
            replay = "held report exact replay; anonymous admission rejected"
            m1.save(
                out / "held-replay.json",
                {
                    "identical_report": True,
                    "anonymous_admission": "rejected",
                    "reason": str(exc),
                    "scores": expected["assessments"],
                },
            )
        else:
            raise AssertionError("A held report entered the quality sample")
    if report["status"] == "complete" and arm in {
        "normal",
        "augment-evidence",
        "augment-multi-source",
    }:
        text = m2_evidence.product_text(plan, capture)
        if arm in {"augment-evidence", "augment-multi-source"}:
            checks = {}
            for fault in (
                "extra",
                "wrong_paragraph",
                "outside",
                "wrong_version",
                "original_rewrite",
                "fact_source_change",
                "missing_check_seal",
                "unwitnessed_valid_source",
            ):
                changed = deepcopy(capture)
                finding = next(f for f in changed["report"]["findings"] if f["route"] == "literary")
                evidence = finding["evidence"]
                if fault == "extra":
                    evidence.append(deepcopy(evidence[1]))
                elif fault == "unwitnessed_valid_source":
                    forged = {**evidence[1], "quote": SOUND[:4], "end": 4}
                    evidence.append(forged)
                elif fault == "wrong_paragraph":
                    evidence[1]["paragraph_id"] = evidence[0]["paragraph_id"]
                elif fault == "outside":
                    evidence[1]["start"] += 1
                    evidence[1]["end"] += 1
                elif fault == "wrong_version":
                    evidence[1]["version"] += 1
                elif fault == "original_rewrite":
                    evidence[0] = deepcopy(evidence[1])
                elif fault == "fact_source_change":
                    changed["trace"]["reports"][0]["basis"][finding["id"]]["facts"][-1][
                        "source"
                    ] = 0
                else:
                    changed["trace"]["seals"] = [
                        r
                        for r in changed["trace"]["seals"]
                        if not (r["stage"] == "checked" and r["route"] == "literary")
                    ]
                changed["trace"]["reports"][0]["findings"] = deepcopy(changed["report"]["findings"])
                try:
                    audit_front(
                        chapter, changed["report"], changed["trace"], changed["wire"], expected
                    )
                except RuntimeError, ValueError, KeyError, IndexError:
                    checks[fault] = "rejected"
                else:
                    raise AssertionError(f"Invalid evidence accepted: {fault}")
                try:
                    m2_evidence.product_text(plan, changed)
                except RuntimeError, ValueError, KeyError, IndexError:
                    pass
                else:
                    raise AssertionError(f"Invalid anonymous evidence accepted: {fault}")
            m1.save(out / "augmented-negative-controls.json", checks)
        m1.save(
            out / "anonymous-single.json", {"text": text, "scope": "formatted synthetic API report"}
        )
        replay = "current-build M2 source audit and full product replay verified"
    summary = {
        "scope": "M2 explicit offline protocol controls, never editorial quality",
        "arm": arm,
        "B": {
            "report_id": report["run_id"],
            "receipt_count": len(seen),
            "status": report["status"],
            "preserved": preserved,
            "read_receipt_hashes": hashes,
            "scores": report["assessments"],
            "actual_dispositions": trace["decisions"],
        },
        "C": {
            "status": "not_applicable",
            "reason": "one synthetic chapter only; all visible source bound by blind_reads",
        },
        "D": {
            "new_model_calls": 0,
            "source": "same B initial report",
            "optical": optical,
            "observations": observations,
            "interaction_status": "pending",
            "evidence": ["viewport.json", "first-screen.png"],
        },
        "paid_model_calls": 0,
        "human_reviews": 0,
        "actual_provider_revision": None,
        "product_replay": replay,
        "placement_check_receipts": [row["placement_receipt"] for row in placement],
    }
    summary["first_task_sha256"] = digest(identity)
    m1.save(out / "first-summary.json", summary)
    m1.save(
        out / "first-seal.json",
        {
            **binding,
            "task_identity": identity,
            "artifacts": {
                name: sha256((out / name).read_bytes()).hexdigest() for name in m1.FIRST_ARTIFACTS
            },
        },
    )
    return summary


async def test_m2_candidate_author_route(tmp_path, monkeypatch):
    monkeypatch.setattr(m1, "offline_gateway", offline_gateway)

    def record_failure(out, *args):
        # The browser's actual locally registered book was authorized only
        # after the independent creation readback. The collector owns both
        # acquisition and any failure receipt, including direct replay.
        created = blind.read(tmp_path / "identity.json")
        return seal_first(out, *args, created_book_id=created["book_id"])

    monkeypatch.setattr(m1, "seal_first", record_failure)
    await m1.test_m1_public_author_route(tmp_path, monkeypatch)
