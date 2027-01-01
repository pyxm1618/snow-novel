"""Run the candidate's actual author route with explicit new-protocol controls.

Uses the unchanged M1 browser, optical capture and origin-only browser routing.
Reuses the M1 synthetic manuscript and initial draft, not its old check answers
as evidence for the additional M2 semantic audit. This is not a real author test.
"""

import json
import os
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import httpx

from app.editorial import gateway
from app.editorial.assessment import SEMANTIC_FIELDS
from benchmarks.review import blind
from benchmarks.review import m1_route_test as m1
from benchmarks.review.m1_ab import fixture_answer, unpack, validate_first_evidence
from benchmarks.review.m1_route_paint import verify_paint_artifacts
from benchmarks.review.trace import audit_front


def candidate_reply(schema, inputs, system, control):
    result = fixture_answer(
        schema, inputs, system, os.environ.get("SNOW_M1_OMIT_INSPECTIONS") == "1"
    )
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
    for row in capture["wire"]:
        schema, inputs, system, answer = unpack(row)
        assert answer == candidate_reply(schema, inputs, system, arm)
    screen = blind.read(out / "viewport.json")
    optical = verify_paint_artifacts(out, screen)
    assert screen["run_id"] == report["run_id"] and screen["report_revision"] == 1
    assert screen["scroll_y"] == screen["panel_scroll"] == 0
    observations = m1.observe_view(report, screen, chapter, api["catalog"])
    expected = {
        ("literary", 1): "pending" if arm == "hold-fact" else "kept",
        ("commercial", 1): "kept",
    }
    # Check actual original candidates, their provenance, disposition, unchanged
    # original quotes, and front/API. A verified book-level score is not presumed.
    preserved = audit_front(chapter, report, trace, wire, expected)
    scores = {a["route"]: a["score"] for a in report["assessments"]}
    scored = [a for a in report["assessments"] if a["route"] == "commercial"]
    assert len(scored) == 1 and scored[0]["score"] == (None if arm == "hold-grade" else 7)
    literary = [a for a in report["assessments"] if a["route"] == "literary"]
    assert len(literary) == 2 and all(
        a["score"] == (None if arm == "hold-fact" else 7) for a in literary
    )
    binding = blind.read(out / "first-binding.json")
    assert (
        binding["run_id"] == report["run_id"]
        and binding["chapter_version"] == chapter["version"]
        and binding["original_reads_equal"]
        and binding["report_revision"] == 1
    )
    # Candidate protocol is checked by the exact current implementation, not
    # by the old build. Full anonymous intake remains conditional on real input.
    replay = "not_applicable: controlled partial or withheld grade"
    if report["status"] == "complete" and arm == "normal":
        plan.chapter_version = chapter["version"]
        text = blind.product_text(plan, capture)
        m1.save(
            out / "anonymous-single.json", {"text": text, "scope": "formatted synthetic API report"}
        )
        replay = "current-build blind.product_text verified"
    m1.save(out / "capture.json", capture)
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
            "score_routes_nonaggregating": scores,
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
    monkeypatch.setattr(m1, "seal_first", seal_first)
    await m1.test_m1_public_author_route(tmp_path, monkeypatch)
