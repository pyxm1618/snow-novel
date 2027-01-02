"""A checked passage supplements the model's quote without replacing it."""

import time
from copy import deepcopy

import pytest
import test_review_benchmark as benchmark
from conftest import candidate_stimulus as stimulus

from benchmarks.review import blind
from benchmarks.review.m2_read_replay import verify_product
from benchmarks.review.stimuli import ANCHOR, BAR, HIDDEN, prepare

wire = benchmark.wire
SUPPORT = "初三午后，杜衡没有签收邮包。"
PREFIX = "🌙风停了。"


@pytest.fixture
async def manuscript(author):
    client, path, _ = author
    book, chapters, _ = await benchmark.import_book(
        client, path, ((BAR, PREFIX + SUPPORT + HIDDEN[0]),)
    )
    return client, path, (book, chapters[0])


def answer(schema, inputs, system):
    reply = stimulus(schema, inputs, system, False)
    if schema == "Draft" and "商业网文编辑。" in system:
        item = reply["candidates"][0]
        item.update(
            judgment=SUPPORT,
            kind="revisit",
            evidence=[ANCHOR],
            effect="等不到回音，阿梨不能放心离开。",
            condition="若阿梨在等回音",
            priority_reason="签收与否关系到去留。",
            cost="删去签收记录，等待就失去了依据。",
            direction="核对签收时间。",
            alternative="也可能是故意拖延。",
        )
        item["premises"][0].update(
            subject="杜衡", predicate="签收", object="邮包", positive=False, time="初三午后"
        )
    return reply


async def test_checked_support_anonymous_reading(manuscript, provider, wire, tmp_path):
    _, _, (book, chapter) = manuscript
    visible = (BAR, PREFIX + SUPPORT)
    seal, plan, ticket = prepare(tmp_path, visible=visible)
    provider.answer = answer
    started = time.monotonic()
    report, trace, sent = await benchmark.review(
        book,
        wire,
        tmp_path,
        "support-reading",
        mode="full",
        scope="chapter",
        context="target",
        goal=plan.goal,
        chapter_id=chapter["id"],
        version=chapter["version"],
        end={"paragraph_id": chapter["paragraphs"][1]["id"], "offset": len(visible[1])},
    )
    capture = {
        "source": plan.source,
        "fresh": True,
        "edition_sha256": plan.edition_sha256,
        "plan": ticket["plan"],
        "build": plan.current,
        "elapsed_ms": round((time.monotonic() - started) * 1000),
        "report": report,
        "trace": trace,
        "wire": sent,
    }
    ordinary, finding = report["findings"]
    assert "checked_support" not in ordinary
    assert [e["quote"] for e in finding["evidence"]] == [BAR]
    assert report["front"][1]["quote"] == BAR
    assert trace["reports"][0]["basis"][finding["id"]]["facts"][0]["source"] == 0
    (link,) = [d for d in trace["dependencies"] if "checked_support" in d]
    assert link["finding_id"] == finding["id"] and link["fact"] == 0
    support = link["checked_support"]
    assert support["quote"] == SUPPORT and support["start"] == len(PREFIX)
    assert support["paragraph_id"] == chapter["paragraphs"][1]["id"]
    assert finding["checked_support"] == support
    blind.save(tmp_path / "current.json", capture)
    assert blind.anonymize(tmp_path, seal) == {"awaiting_review": 1, "untested": 2}
    text = blind.read(tmp_path / (ticket["labels"]["current"] + ".json"))["text"]
    assert text.endswith(f"系统核验原文 · {SUPPORT}")
    assert BAR not in text.split("\n\n")[1]
    assert text.count("系统核验原文") == 1 and HIDDEN[0] not in text
    reject_mismatches(plan, ticket, capture)


def test_visible_quote_matches_author_excerpt_without_changing_evidence():
    row = {"quote": BAR}
    assert blind.visible_quote(row, {}) == BAR
    limit = "初" * 41 + "🌙"
    for tail, suffix in (("", ""), ("签收", "…")):
        finding = {"checked_support": {"quote": limit + tail}}
        assert blind.visible_quote(row, finding) == "系统核验原文 · " + limit + suffix
        assert finding["checked_support"]["quote"] == limit + tail and row["quote"] == BAR


def reject_mismatches(plan, ticket, capture):
    for case in (
        "omit",
        "replace",
        "wrong_finding",
        "wrong_call",
        "duplicate",
        "original",
        "extra",
    ):
        changed = deepcopy(capture)
        trace = changed["trace"]
        reports = [changed["report"], trace["reports"][0]]
        (link,) = [d for d in trace["dependencies"] if "checked_support" in d]
        if case == "omit":
            for report in reports:
                del report["findings"][1]["checked_support"]
            trace["dependencies"].remove(link)
        elif case == "replace":
            # A real, in-range quotation is still wrong for this fact.
            wrong = reports[0]["findings"][1]["evidence"][0]
            for report in reports:
                report["findings"][1]["checked_support"] = wrong
            link["checked_support"] = wrong
        elif case == "wrong_finding":
            link["finding_id"] = reports[0]["findings"][0]["id"]
        elif case == "wrong_call":
            link["receipt"] = next(
                c["id"]
                for c in trace["calls"]
                if c["stage"] == "check" and c["route"] == "literary"
            )
        elif case == "duplicate":
            trace["dependencies"].append(link)
        elif case == "original":
            for report in reports:
                report["findings"][1]["evidence"] = [link["checked_support"]]
                report["front"][1]["quote"] = SUPPORT
        elif case == "extra":
            for report in reports:
                report["findings"][0]["checked_support"] = link["checked_support"]
        with pytest.raises(RuntimeError, match="Inconsistent"):
            blind.independent(plan, changed, "current", ticket, set())


@pytest.fixture(autouse=True)
def exact_candidate_product_replay(monkeypatch):
    # Current product captures use the independently adjudicated read protocol.
    # Frozen M1 replay files and their separate baseline tests are unchanged.
    monkeypatch.setattr(blind, "verify_product", verify_product)
