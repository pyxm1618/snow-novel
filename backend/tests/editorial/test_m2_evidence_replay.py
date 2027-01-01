"""Recorded check-prefix and separate support citations through actual candidate API/PG."""

from copy import deepcopy

import pytest
import test_review_benchmark as benchmark
import test_review_support as support
from test_proofs import reveal, trace
from test_revisions import edit
from test_worker import begin

from benchmarks.review.m2_evidence import EvidenceAudit
from benchmarks.review.stimuli import BAR, GOALS, HIDDEN

wire = benchmark.wire


@pytest.mark.parametrize("case", ["earlier", "valid"])
async def test_replayed_first_proof_uses_only_actual_earlier_receipt(
    manuscript, provider, wire, case
):
    source = await edit(manuscript, "雨还在下。钟楼没有响。钟摆已拆下。")
    reveal(provider, case)
    report = await begin(source, mode="focused", criteria=["叙述距离"])
    recorded = await trace(source, report)
    finding = report["findings"][0]
    assert finding["status"] == ("pending" if case == "earlier" else "verified")
    assert len(finding["counter"]) == (1 if case == "earlier" else 0)
    EvidenceAudit(source[2], report, recorded, wire).verify(finding)
    changed = deepcopy(recorded)
    changed["dependencies"] = [d for d in changed["dependencies"] if d["stage"] != "first_proof"]
    with pytest.raises(RuntimeError, match="first-proof dependency"):
        EvidenceAudit(source[2], report, changed, wire).verify(finding)


async def test_replayed_checked_support_preserves_actual_source(author, provider, wire, tmp_path):
    client, path, _ = author
    visible = support.PREFIX + support.SUPPORT
    book, chapters, _ = await benchmark.import_book(client, path, ((BAR, visible + HIDDEN[0]),))
    chapter = chapters[0]
    provider.answer = support.answer
    report, recorded, sent = await benchmark.review(
        book,
        wire,
        tmp_path,
        "m2-replayed-support",
        mode="full",
        scope="chapter",
        context="target",
        goal=GOALS[0],
        chapter_id=chapter["id"],
        version=chapter["version"],
        end={"paragraph_id": chapter["paragraphs"][1]["id"], "offset": len(visible)},
    )
    finding = next(f for f in report["findings"] if f["route"] == "commercial")
    assert finding["checked_support"]["quote"] == support.SUPPORT
    audit = EvidenceAudit(chapter, report, recorded, sent)
    audit.verify(finding)
    false = deepcopy(finding)
    false["checked_support"] = false["evidence"][0]
    with pytest.raises(RuntimeError, match="Unwitnessed evidence"):
        audit.verify(false)
