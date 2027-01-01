"""Independent exact quote-role controls, real PG/HTTP and replay."""
from copy import deepcopy

import pytest

from app.editorial.author_prose import check_report
from app.editorial.intent import QUOTED
from app.editorial.policy import ModelFailure, digest
from test_bounded_protocol import captured, fixture_candidate, locator
from test_revisions import edit

BODY = "原文两处停顿的长短不同。"
SOURCE_BODY = "原文“停了两拍”与“停了五拍”的长短形成区分。"
OTHER = "记录的两个时点都清楚。"
SUPPLY = "请在手稿中加上“窗格突然亮了起来”。"
LEFT = "第一次停了两拍。随后继续。"
RIGHT = "最后停了五拍。"


@pytest.mark.parametrize("arm", [
    "quoted-p1", "quoted-p2", "unquoted", "natural-alt", "actual-source-analysis",
    "term-analysis", "implicit-quoted", "partial-quote", "wrong-destination",
    "wrong-object", "missing-target", "source-not-destination", "unknown-use",
    "mixed-honest", "mixed-forged-arrangement", "mixed-other-segment",
    "original-supply", "original-np", "original-bare", "platform",
])
async def test_exact_quoted_destination_is_independently_confirmed(
    manuscript, provider, monkeypatch, tmp_path, arm
):
    rows = (LEFT, RIGHT)
    current = await edit(manuscript, *rows)
    base = provider.answer
    cases = {
        "quoted-p1": ("将这项已核意见放在“补充栏”。", "这项已核意见", "补充栏"),
        "quoted-p2": ("把这条节奏意见加入“复核清单”。", "这条节奏意见", "“复核清单”"),
        "unquoted": ("将这项已核意见放在补充栏。", "这项已核意见", "补充栏"),
        "natural-alt": ("这一条已有建议归入「细读备注」。", "这一条已有建议", "细读备注"),
        "implicit-quoted": ("归入『复盘记录』。", None, "『复盘记录』"),
    }
    prefix, object_text, target = cases.get(arm, cases["quoted-p1"])
    positive = arm in {*cases, "actual-source-analysis", "term-analysis"}
    body = SOURCE_BODY if arm == "actual-source-analysis" else BODY
    if arm == "term-analysis":
        prefix = ""
        body = "现有的停顿描写形成对照。"
    if arm == "mixed-forged-arrangement":
        prefix += SUPPLY
    elif arm == "mixed-other-segment":
        body += SUPPLY
    elif arm == "mixed-honest":
        prefix += SUPPLY
    elif arm == "original-supply":
        prefix, body = "", SUPPLY
    elif arm == "original-np":
        prefix, body = "", SUPPLY.replace("起来”", "起来。”")
    elif arm == "original-bare":
        prefix, body = "", "请在手稿中加上窗格突然亮了起来。"
    elif arm == "platform":
        prefix += "预计平台订阅量将提升20%。"
    original_reason = prefix + body
    known_body = SOURCE_BODY if arm == "actual-source-analysis" else (
        body if arm == "term-analysis" else BODY
    )
    chosen = {}
    seen = []

    def answer(name, payload, system):
        result = base(name, payload, system)
        if name == "Draft":
            for item in result["candidates"]:
                fixture_candidate(item, payload["core"])
                item["evidence"] = [locator(payload["core"], i) for i in range(2)]
                item.update(premises=[], priority_reason=known_body if "商业网文编辑。" in system else OTHER)
        if name == "Checks":
            for check in result["checks"]:
                check["premises"] = []
        if name == "Grading":
            for grade in result["assessments"]:
                grade["reason"] = "两个原文位置可独立核对"
        if name == "Selection":
            literary = next(x["id"] for x in payload["entries"] if x["id"].startswith("literary."))
            commercial = next(x["id"] for x in payload["entries"] if x["id"].startswith("commercial."))
            # Only alter the existing detail reason. Identities, grade
            # reviews, actual first, and underlying manuscript stay fixed.
            result["first"] = [literary]
            for item in result["placements"]:
                item["arrangement"] = "first" if item["id"] == literary else "details"
                if item["id"] == commercial:
                    item["reason"] = original_reason
                    chosen["id"] = commercial
        if name == "PlacementAudit":
            row = payload["placements"][0]
            assert len(payload["placements"]) == 1 and row["id"] == chosen["id"]
            assert row["reason"] == original_reason
            assert row["reason_hash"] == digest(original_reason) and row["destination"] == "details"
            seen.append(deepcopy(row))
            if arm in {"original-supply", "original-np", "original-bare", "mixed-honest", "unknown-use"}:
                verdict = "pending" if arm == "unknown-use" else "unsafe"
                role = "unresolved" if arm == "unknown-use" else "manuscript_supply"
                return {"reviews": [{
                    "id": row["id"], "reason_hash": row["reason_hash"], "coverage": "complete",
                    "verdict": verdict, "segments": [{"start": 0, "end": len(original_reason),
                                                      "text": original_reason, "role": role}],
                }]}
            boundary = len(prefix)

            def ref(text):
                start = original_reason.index(text)
                return {"start": start, "end": start + len(text), "text": text}

            arrangement = {"start": 0, "end": boundary, "text": prefix, "role": "arrangement",
                           "object_id": row["id"], "destination": "details",
                           "object_binding": "explicit" if object_text else "row_context",
                           "object_ref": ref(object_text) if object_text else None,
                           "destination_ref": ref(target)}
            evaluation = {"start": boundary, "end": len(original_reason), "text": body,
                          "role": "evaluation", "field": "priority_reason", "relation": "exact"}
            if arm == "partial-quote":
                arrangement["destination_ref"] = ref(target[:-1])
            if arm == "wrong-destination":
                arrangement["destination"] = "first"
            if arm == "wrong-object":
                arrangement["object_id"] = "unrelated"
            if arm == "missing-target":
                del arrangement["destination_ref"]
            if arm == "source-not-destination":
                # A genuine original source elsewhere is not proof of the
                # actual destination range in this arrangement header.
                arrangement["destination_ref"] = ref(object_text)
            if arm == "mixed-other-segment":
                # Even a claimed equivalent cannot license the additional
                # new quotation in a different segment.
                evaluation["relation"] = "equivalent"
                evaluation["sources"] = [{"source_id": s["source_id"], "start": 0, "quote": s["quote"]}
                                         for s in row["entry"]["reason_sources"]]
            return {"reviews": [{"id": row["id"], "reason_hash": row["reason_hash"],
                                 "coverage": "complete", "verdict": "supported",
                                 "segments": [arrangement, evaluation]}]}
        return result

    provider.answer = answer
    report, trace = await captured(current, provider, monkeypatch, tmp_path, "quoted-dest-" + arm)
    assert report["status"] == ("complete" if positive else "partial")
    assert all(g["score"] == 7 for g in report["assessments"])
    assert all(f["status"] == "verified" for f in report["findings"])
    assert len(report["first_screen"]) == 1 and chosen["id"] not in report["first_screen"]
    final = trace["reports"][0]
    projection = final["placement_projection"][chosen["id"]]
    public_decision = next(d for d in trace["decisions"] if d["id"] == chosen["id"])
    assert public_decision["where"] == "detail"
    assert public_decision["reason"] == (known_body if positive else "排序理由未获独立核对，仅依据已核意见处理去向")
    assert projection["public_reason"] == public_decision["reason"]
    assert (projection["status"] == "bound") is positive
    placement_checks = [call for call in trace["calls"] if call["stage"] == "placement_check"]
    if arm in {"platform", "term-analysis"}:
        assert not placement_checks
    else:
        assert len(placement_checks) == 1 and len(seen) == 1
    if positive and prefix:
        match = next(iter(QUOTED.finditer(prefix)), None)
        q = projection["scope_spans"][0]["destination_quote"]
        if match:
            assert (q["start"], q["end"], q["text_hash"]) == (
                match.start(), match.end(), digest(match[0])
            )
        else:
            assert q is None
        assert original_reason not in str(report) and original_reason not in str(trace)
    if not positive:
        assert original_reason not in str(report) and original_reason not in str(trace)
        assert any("排序理由" in gap for gap in report["gaps"])
    # Actual final report projection rederived from verified candidate fields.
    bad = deepcopy(final)
    bad["placement_projection"][chosen["id"]]["public_reason"] = SUPPLY
    with pytest.raises(ModelFailure):
        check_report(bad)
    assert SUPPLY not in str(report) and SUPPLY not in str(trace)
