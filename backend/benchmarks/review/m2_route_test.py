"""Run the candidate's actual author route with explicit new-protocol controls.

Uses the unchanged M1 browser, optical capture and origin-only browser routing.
Reuses the M1 synthetic manuscript and initial draft, not its old check answers
as evidence for the additional M2 semantic audit. This is not a real author test.
"""

import json
import os
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import httpx

from app.editorial import gateway
from app.editorial.assessment import SEMANTIC_FIELDS, Checks
from app.editorial.policy import digest
from benchmarks.review import blind, m2_evidence
from benchmarks.review import m1_route_test as m1
from benchmarks.review.m1_ab import fixture_answer, unpack, validate_first_evidence
from benchmarks.review.m1_route_paint import verify_paint_artifacts
from benchmarks.review.m2_evidence import audit_front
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


def candidate_reply(schema, inputs, system, control):
    result = fixture_answer(
        schema, inputs, system, os.environ.get("SNOW_M1_OMIT_INSPECTIONS") == "1"
    )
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
                index = premise["source"]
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
    if (
        schema == "Grading"
        and control == "hold-grade"
        and inputs["verified"][0]["id"].startswith("commercial.")
    ):
        for assessment in result["assessments"]:
            assessment["reason"] = "本项的分数不应超过四分。"
    if schema == "Selection":
        result["score_reviews"] = [
            {
                "grade_id": grade["id"],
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


def seal_first(out, wire, plan, control, _):
    api = blind.read(out / "api-first.json")
    report, trace, chapter = (api[k] for k in ("report", "trace", "chapter"))
    capture = {**api, "wire": list(wire)}
    seen, hashes = validate_first_evidence(capture)
    arm = os.environ.get("SNOW_M2_ROUTE_CONTROL", "normal")
    screen = blind.read(out / "viewport.json")
    optical = verify_paint_artifacts(out, screen)
    assert screen["run_id"] == report["run_id"] and screen["report_revision"] == 1
    assert screen["scroll_y"] == screen["panel_scroll"] == 0
    binding = blind.read(out / "first-binding.json")
    assert (
        binding["run_id"] == report["run_id"]
        and binding["chapter_version"] == chapter["version"]
        and binding["original_reads_equal"]
        and binding["report_revision"] == 1
    )
    m1.save(out / "capture.json", capture)
    m1.save(
        out / "raw-first-seal.json",
        {
            **binding,
            "artifacts": {
                name: sha256((out / name).read_bytes()).hexdigest()
                for name in (
                    "capture.json",
                    "api-first.json",
                    "viewport.json",
                    "first-screen.png",
                    "first-binding.json",
                )
            },
            "scope": "identity-bound raw first evidence, not expected behaviour or anonymous admission",
        },
    )
    for row in capture["wire"]:
        schema, inputs, system, answer = unpack(row)
        assert answer == candidate_reply(schema, inputs, system, arm)
    observations = m1.observe_view(report, screen, chapter, api["catalog"])
    expected = {
        ("literary", 1): "pending" if arm == "hold-fact" or arm in MIXED else "kept",
        ("commercial", 1): "kept",
    }
    # Check actual original candidates, their provenance, disposition, unchanged
    # original quotes, and front/API. A verified book-level score is not presumed.
    preserved = audit_front(chapter, report, trace, wire, expected)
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
            sealed = next(s for s in changed["trace"]["seals"] if s.get("receipt") == call["id"])
            sealed["checks"] = Checks.model_validate(answer).model_dump(mode="json")["checks"]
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
    assert len(scored) == 1 and scored[0]["score"] == (None if arm == "hold-grade" else 7)
    literary = [a for a in report["assessments"] if a["route"] == "literary"]
    assert len(literary) == 2 and all(
        a["score"] == (None if arm == "hold-fact" or arm in MIXED else 7) for a in literary
    )
    # Candidate protocol is checked by the exact current implementation, not
    # by the old build. Full anonymous intake remains conditional on real input.
    replay = "not_applicable: controlled partial or withheld grade"
    if report["status"] == "complete" and arm in {
        "normal",
        "augment-evidence",
        "augment-multi-source",
    }:
        plan.chapter_version = chapter["version"]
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
    }
    m1.save(out / "first-summary.json", summary)
    m1.save(
        out / "first-seal.json",
        {
            **binding,
            "artifacts": {
                name: sha256((out / name).read_bytes()).hexdigest() for name in m1.FIRST_ARTIFACTS
            },
        },
    )
    return summary


async def test_m2_candidate_author_route(tmp_path, monkeypatch):
    monkeypatch.setattr(m1, "offline_gateway", offline_gateway)

    def record_failure(out, *args):
        try:
            return seal_first(out, *args)
        except Exception as exc:
            if (out / "raw-first-seal.json").is_file():
                m1.save(
                    out / "first-validation-failure.json",
                    {
                        "status": "failed",
                        "anonymous_admission": False,
                        "raw_first_sealed": True,
                        "error_type": type(exc).__name__,
                    },
                )
            raise

    monkeypatch.setattr(m1, "seal_first", record_failure)
    await m1.test_m1_public_author_route(tmp_path, monkeypatch)
