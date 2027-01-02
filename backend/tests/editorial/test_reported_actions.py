"""A reported claim and independently recorded action have different evidentiary roles."""

import json
from hashlib import sha256

import pytest
from test_correction_sources import premise
from test_revisions import edit
from test_worker import begin

DENIAL = "检票员说，昨夜旅客没登上列车。"
RECORD = "录像拍到旅客昨夜登上了列车。"


@pytest.mark.parametrize(
    "lines,source,positive,judgment,channel,expected",
    [
        ([DENIAL], 0, False, "旅客没有上车。", "objective", False),
        ([DENIAL], 0, False, "旅客昨夜没有登上列车。", "objective", False),
        ([DENIAL], 0, False, "检票员说，旅客没有上车。", "statement", True),
        ([DENIAL, RECORD], 0, False, "旅客没有上车。", "objective", False),
        ([DENIAL, RECORD], 1, False, "旅客没有上车。", "objective", False),
        ([DENIAL, RECORD], 1, True, "旅客昨夜登上了列车。", "objective", True),
        (["监控画面显示，昨夜旅客登上列车。"], 0, True, "旅客登上列车。", "objective", True),
        (["录像拍到站长昨夜登上了列车。"], 0, True, "旅客登上列车。", "objective", False),
        (["录像拍到站长昨夜登上了列车。"], 0, True, "旅客上车了。", "objective", False),
        (["检票员说：“昨夜旅客没有登上列车。”"], 0, False, "旅客没有上车。", "objective", False),
        (["录像拍到旅客昨夜登上了客轮。"], 0, True, "旅客登上列车。", "objective", False),
        (["录像拍到旅客今夜登上了列车。"], 0, True, "旅客登上列车。", "objective", False),
        (["据说录像拍到旅客昨夜登上了列车。"], 0, True, "旅客登上列车。", "objective", False),
        (["如果录像拍到旅客昨夜登上了列车。"], 0, True, "旅客登上列车。", "objective", False),
        (["检票员说，" + RECORD], 0, True, "旅客登上列车。", "objective", False),
        (["检票员说：“" + RECORD + "”"], 0, True, "旅客登上列车。", "objective", False),
    ],
)
async def test_check_distinguishes_report_from_recording(
    manuscript, provider, lines, source, positive, judgment, channel, expected
):
    current = await edit(manuscript, *lines)
    original = provider.answer
    fact = premise("旅客", "登上", "列车", source, positive) | {"channel": channel}

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Draft":
            reply["candidates"][0].update(
                evidence=[{"ref": f"p{n}", "quote": line} for n, line in enumerate(lines, 1)],
                premises=[fact],
                judgment=judgment,
            )
        return reply

    provider.answer = answer
    report = await begin(current, mode="focused", criteria=["叙述距离"])
    (check,) = [payload for name, payload, _ in provider.calls if name == "Checks"]
    assert [row["text"] for row in check["core"]] == lines
    (candidate,) = check["candidates"]
    # The independent Checks wire names the original Draft occurrences,
    # while Draft/domain fact sources remain their original ordinals.
    # Derive the frozen namespace independently of the production helper.
    namespace = sha256(
        json.dumps(candidate["id"], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:16]
    evidence_ids = [f"E:{namespace}:{n}" for n in range(len(lines))]
    assert candidate["evidence_ids"] == evidence_ids
    assert candidate["source_prefix"] == f"S:{namespace}:"
    assert candidate["evidence"] == [
        {"ref": f"p{n}", "quote": line, "start": None} for n, line in enumerate(lines, 1)
    ]
    assert type(fact["source"]) is int and fact["source"] == source
    assert candidate["premises"] == [fact | {"source": evidence_ids[source]}]
    (received,) = candidate["premises"]
    locator = candidate["evidence"][evidence_ids.index(received["source"])]
    (row,) = [row for row in check["core"] if row["ref"] == locator["ref"]]
    assert row["ref"] == f"p{source + 1}"
    assert row["text"] == locator["quote"] == lines[source]
    (item,) = report["findings"]
    assert item["id"] == candidate["id"]
    assert [e["quote"] for e in item["evidence"]] == lines
    if not expected:
        assert "引文" in item["reason"] or "缺少" in item["reason"]
        assert not any(name == "Grading" for name, _, _ in provider.calls)
    assert item["status"] == ("verified" if expected else "pending")
    assert report["first_screen"] == ([item["id"]] if expected else [])
    assert report["assessments"][0]["score"] == (7 if expected else None)
