"""Private natural questions nominate retrieval, never publish model-derived prose."""

import base64
import json
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID

import pytest
from first_review_contract import (
    assert_first_report_without_supplement,
    assert_missing_free_discovery_stops_before_score,
)
from test_worker import begin

from app.db import bind_scope, sessions
from app.editorial.discovery import find_sources
from app.editorial.first_read import Probe
from app.editorial.policy import digest
from app.editorial.reading import Scope, Span
from app.editorial.store import latest
from benchmarks.review.m2_read_controls import synthetic_read_checks

# Completely invented for these controls; nothing from the held-out corpus.
PRIVATE_LINE = "一枚蓝玻璃铜币在地底的潮汐上燃烧。"
PARAPHRASE = "藏于地下的潮水与蓝色火焰交错"
HELD = "请把末句改成：" + PRIVATE_LINE
KNOWN = "钟楼"
NOT_IN_BOOK = "从未出现的海港守门人"


@pytest.mark.parametrize("arm", [
    "discover-question", "discover-term", "discover-paraphrase",
    "initial-question", "initial-term", "mixed", "source-only", "malformed-query",
])
async def test_raw_lookup_cannot_escape_checked_source_projection(manuscript, provider, arm):
    base = provider.answer
    private = []
    safe_note = "雨声和钟楼静默形成等待的反差。"

    def answer(name, payload, system):
        reply = base(name, payload, system)
        if name == "Read" and "开放审读。" in system:
            reply["note"] = safe_note if arm == "source-only" else HELD
            if arm in {"initial-question", "initial-term", "mixed"}:
                reply["queries"] = [{
                    "question": f"正文是否真的有这句话{PRIVATE_LINE}" if arm != "initial-term"
                    else "核对原文词句",
                    "terms": [KNOWN, PRIVATE_LINE, NOT_IN_BOOK],
                    "purpose": "chronology",
                }]
            return reply
        if name == "ProbeList" and "read_units" in payload:
            checks = synthetic_read_checks(payload)
            reply["read_checks"] = checks
            free_note = payload["read_units"][0]["content"]["text"]
            if free_note not in {HELD, safe_note}:
                return reply
            if arm != "source-only":
                next(u for u in checks if u["id"] == "note")["role"] = "new_prose"
            query = {"question": "谁确实听到了钟楼的声音？",
                     "terms": [KNOWN], "purpose": "perspective"}
            if arm in {"discover-question", "mixed"}:
                query["question"] = f"手稿里有没有出现{PRIVATE_LINE}"
                query["terms"].append(NOT_IN_BOOK)
            elif arm == "discover-term":
                query["terms"].extend([PRIVATE_LINE, NOT_IN_BOOK])
            elif arm == "discover-paraphrase":
                query["question"] = f"这一段是否早已交代了{PARAPHRASE}？"
                query["terms"].extend(["地底的潮汐", "蓝玻璃铜币", NOT_IN_BOOK])
            reply["queries"] = [query]
            if arm == "malformed-query":
                reply["queries"].extend([
                    None, [PRIVATE_LINE], {"question": PRIVATE_LINE},
                    {"question": PRIVATE_LINE, "terms": [PRIVATE_LINE], "purpose": PARAPHRASE},
                ])
            if arm == "mixed":
                reply["queries"].append(
                    {"question": f"是否出现过{PARAPHRASE}", "terms": [NOT_IN_BOOK],
                     "purpose": "counterexample"}
                )
                reply["queries"].append(
                    {"question": HELD, "terms": [PRIVATE_LINE], "purpose": "source_check"}
                )
            private.append(deepcopy(reply))
        return reply

    provider.answer = answer
    report = await begin(manuscript, goal="营造等待感")
    assert report["status"] == ("complete" if arm == "source-only" else "partial")
    assert len(report["first_screen"]) == 2 and len(report["assessments"]) == 3
    client, path, chapter = manuscript
    trace = (await client.get(path + "/reviews/" + report["run_id"] + "/trace")).json()
    assert_first_report_without_supplement(trace, provider)
    lookup = next(d for d in trace["dependencies"] if d.get("route") == "free" and d["stage"] == "lookup")
    gate = next(s for s in trace["seals"] if s["stage"] == "read_reviewed" and s["route"] == "free")
    assert lookup["review_receipt"] == gate["receipt"]
    assert len(private) == 1
    private_call = next(c for c in trace["calls"] if c["key"] == "free.discover.0")
    assert private_call["answer_hash"] == gate["review_answer_hash"] == digest(
        json.dumps(private[0], ensure_ascii=False)
    )
    assert lookup["terms"] == [KNOWN]
    match = next(q["matches"][0] for q in lookup["queries"] if q["origin"] == "discover" and q["matches"])
    literal = chapter["paragraphs"][0]["text"]
    assert match["ref"] == "p1" and match["paragraph_id"] == chapter["paragraphs"][0]["id"]
    assert literal[match["start"]:match["end"]] == match["quote"] == KNOWN
    assert match["hash"] == digest(["", KNOWN])
    assert all("question" not in q and "terms" not in q for q in lookup["queries"])
    note = next(u for u in gate["units"] if u["id"] == "note")
    assert note["disposition"] == ("admitted" if arm == "source-only" else "held")
    assert next(u for u in gate["units"] if u["id"] == "effects.0")["disposition"] == "admitted"
    if arm in {"initial-question", "initial-term", "mixed"}:
        init = next(q for q in lookup["queries"] if q["origin"] == "read")
        u = next(u for u in gate["units"] if u["id"] == init["source_unit"])
        assert u["disposition"] == "lookup_only" and not u["used_original"]
        assert init["source_hash"] == u["content_hash"] and u["lookup_id"] == init["id"]
        assert init["purpose"] == "chronology"
    if arm == "malformed-query":
        assert len(lookup["queries"]) == 1
        assert any("4 项结构未通过核验" in gap for gap in gate["gaps"])
    if arm == "mixed":
        unmatched = next(q for q in lookup["queries"] if q["purpose"] == "counterexample")
        assert unmatched["status"] == "no_visible_witness" and unmatched["matches"] == []
        assert any("查证问题受守门限制" in gap for gap in gate["gaps"])
    later = [p for n, p, _ in provider.calls if n in {"Draft", "Checks", "OmissionProposal", "Grading", "Selection"}]
    for surface in [trace, report, *later]:
        encoded = json.dumps(surface, ensure_ascii=False)
        assert all(
            value not in encoded
            for value in (PRIVATE_LINE, PARAPHRASE, NOT_IN_BOOK,
                          "地底的潮汐", "蓝玻璃铜币", "谁确实听到了钟楼的声音？")
        )
    target = [p for p in later if "requested" in p.get("observations", {})]
    assert any(
        q["purpose"] == "perspective" and any(hit["quote"] == KNOWN for hit in q["sources"])
        for p in target for q in p["observations"]["requested"]
    )
    # The actual original wire and private persisted input are retained; no
    # output by string matching or mutating the private model reply.
    owner = UUID((await client.get("auth/me")).json()["id"])
    book = UUID(path.split("/")[-1])
    async with sessions().begin() as db:
        await bind_scope(db, owner, book)
        ctx = SimpleNamespace(db=db, owner_id=owner, book_id=book)
        raw = await latest(ctx, UUID(report["run_id"]), "answer", "free.discover.0")
        assert raw.payload["read_checks"] == private[0]["read_checks"]
        assert raw.payload["queries"] == private[0]["queries"]


@pytest.mark.parametrize("mode,expected", [("missing", "failed"), ("explicit", "partial")])
async def test_required_outer_check_list_not_fabricated(manuscript, provider, mode, expected):
    base = provider.answer

    def answer(name, payload, system):
        reply = base(name, payload, system)
        if name == "ProbeList" and "read_units" in payload:
            reply["read_checks"] = synthetic_read_checks(payload)
            if not payload["task"]["standards"]:
                # The default provider is a controlled fixture that supplies
                # missing checks; bypass its injection with a nonparticipating
                # outer field then use raw HTTP below for exact missing wire.
                reply["read_checks"] = []
        return reply

    # Test the explicit empty case through the same actual queue. The missing
    # field is independently exercised with exact HTTP by G's original test;
    # here use gateway's mock transport directly to remove only the wire key.
    provider.answer = answer
    if mode == "missing":
        from app.editorial import gateway

        actual = provider.respond

        async def drop(request):
            response = await actual(request)
            body = response.json()
            payload = json.loads(json.loads(request.content)["messages"][1]["content"])
            if "read_units" in payload and not payload["task"]["standards"]:
                answer = json.loads(body["choices"][0]["message"]["content"])
                del answer["read_checks"]
                body["choices"][0]["message"]["content"] = json.dumps(answer, ensure_ascii=False)
            return httpx.Response(200, json=body)

        import httpx

        original = gateway.httpx
        try:
            gateway.httpx = SimpleNamespace(
                HTTPError=httpx.HTTPError, Timeout=httpx.Timeout,
                AsyncClient=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(drop), **kw),
            )
            report = await begin(manuscript)
        finally:
            gateway.httpx = original
    else:
        report = await begin(manuscript)
    assert report["status"] == expected
    client, path, _ = manuscript
    trace = (await client.get(path + "/reviews/" + report["run_id"] + "/trace")).json()
    gate = [s for s in trace["seals"] if s["stage"] == "read_reviewed" and s["route"] == "free"]
    call = next(c for c in trace["calls"] if c["key"] == "free.discover.0")
    if mode == "missing":
        assert not gate and not trace["reports"] and call["status"] == "invalid"
        assert_missing_free_discovery_stops_before_score(trace, provider)
        assert report["report_revision"] == 0
        assert not report["first_screen"] and not report["findings"] and not report["assessments"]
        owner = UUID((await client.get("auth/me")).json()["id"])
        book = UUID(path.split("/")[-1])
        async with sessions().begin() as db:
            await bind_scope(db, owner, book)
            ctx = SimpleNamespace(db=db, owner_id=owner, book_id=book)
            run = UUID(report["run_id"])
            assert await latest(ctx, run, "preview") is None
            assert await latest(ctx, run, "answer", "free.discover.0") is None
            wire = await latest(ctx, run, "answer_wire", "free.discover.0")
            content = base64.b64decode(wire.payload["content_b64"])
            assert wire.payload["wire_sha256"] == call["raw_wire_sha256"] == digest(content)
            assert wire.payload["answer_hash"] == call["answer_hash"] == digest(content.decode("utf-8"))
            assert "read_checks" not in json.loads(content)
    else:
        assert len(gate) == 1 and gate[0]["review_check_count"] == 0
        assert all(u["disposition"] == "held" for u in gate[0]["units"])
        assert call["status"] == "received"
        assert_first_report_without_supplement(trace, provider)


def test_omitted_search_hit_is_not_a_visible_witness():
    core = Span("p1", "chapter", 1, "p-one", None, 0, 0, "原文开头。")
    distant = Span("p2", "earlier", 1, "p-two", None, 1, 0, "真正的检索词在远处。")
    scope = Scope([core], [core, distant], [], [], {"p1": core, "p2": distant}, {}, {})
    _, dep = find_sources(
        scope, [Probe(question=PRIVATE_LINE, terms=["检索词", NOT_IN_BOOK])], [core], 1
    )
    assert dep["queries"][0]["status"] == "no_visible_witness"
    assert dep["queries"][0]["matches"] == [] and dep["terms"] == []
    assert dep["omitted"]
    assert PRIVATE_LINE not in json.dumps(dep, ensure_ascii=False)
    assert NOT_IN_BOOK not in json.dumps(dep, ensure_ascii=False)
