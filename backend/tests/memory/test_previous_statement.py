"""Use narrative adjacency for corrections even when event times are reversed."""

import pytest

from .test_r2_panels import panel_states
from .test_r3_world import object_events


@pytest.mark.parametrize(
    ("followup", "expected"),
    [
        (["前一句话是假的。"], "negated"),
        (["前句纯属杜撰。"], "negated"),
        (["　", "上述内容是捏造的。"], "negated"),
        (["我收回前一句话。"], "negated"),
        (["前一句并非谎话。"], "fact"),
        (["前一句是谎言吗？"], "hypothesis"),
        (["亭外下起雨来。", "前一句是假的。"], "fact"),
        (["前一句中的传闻是假的。"], "fact"),
    ],
)
async def test_only_the_immediately_preceding_statement_can_be_retracted(book, followup, expected):
    fact = "第六天，唯一的翡翠杯完整无缺。"
    chapter = await book.append(fact, *followup)
    await book.append("第一天，唯一的翡翠杯摔碎了。")
    await book.work()
    for panel in await panel_states(book, chapter):
        [event] = object_events(panel, chapter["id"])
        assert event["modality"] == expected
        assert any(row["kind"] == "conflict" for row in panel["alerts"]) == (expected == "fact")
        if expected != "fact":
            assert event["state"] == "待核"
            assert [item["quote"] for item in event["counter"]] == [followup[-1]]
