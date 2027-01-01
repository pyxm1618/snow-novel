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
    manuscript, provider, wire, case, tmp_path
):
    source = await edit(manuscript, "雨还在下。钟楼没有响。钟摆已拆下。")
    reveal(provider, case)
    report = await begin(source, mode="focused", criteria=["叙述距离"])
    recorded = await trace(source, report)
    finding = report["findings"][0]
    assert finding["status"] == ("pending" if case == "earlier" else "verified")
    assert len(finding["counter"]) == (1 if case == "earlier" else 0)
    EvidenceAudit(source[2], report, recorded, wire).verify(finding)
    benchmark.save(
        "m2-replayed-first-" + case,
        {
            "chapter": source[2],
            "report": report,
            "trace": recorded,
            "wire": wire,
        },
        tmp_path,
    )
    changed = deepcopy(recorded)
    changed["dependencies"] = [d for d in changed["dependencies"] if d["stage"] != "first_proof"]
    with pytest.raises(RuntimeError, match="first-proof dependency"):
        EvidenceAudit(source[2], report, changed, wire).verify(finding)


async def test_replayed_checked_support_preserves_actual_source(
    manuscript, provider, wire, tmp_path
):
    visible = support.PREFIX + support.SUPPORT
    source = await edit(manuscript, BAR, visible + HIDDEN[0])
    chapter = source[2]
    provider.answer = support.answer
    report = await begin(
        source,
        mode="full",
        scope="chapter",
        context="target",
        goal=GOALS[0],
        end={"paragraph_id": chapter["paragraphs"][1]["id"], "offset": len(visible)},
    )
    recorded = await trace(source, report)
    sent = wire
    benchmark.save(
        "m2-replayed-support",
        {
            "chapter": chapter,
            "report": report,
            "trace": recorded,
            "wire": wire,
        },
        tmp_path,
    )
    finding = next(f for f in report["findings"] if f["route"] == "commercial")
    assert finding["checked_support"]["quote"] == support.SUPPORT
    audit = EvidenceAudit(chapter, report, recorded, sent)
    audit.verify(finding)
    false = deepcopy(finding)
    false["checked_support"] = false["evidence"][0]
    with pytest.raises(RuntimeError, match="Unwitnessed evidence"):
        audit.verify(false)
