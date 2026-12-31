"""Postposed participants do not turn preceding locations into people."""

import pytest

from app.memory.actors import recheck_local_actor
from app.memory.local import names

from .test_lookup import search
from .test_perspective import people


@pytest.mark.parametrize(
    "line",
    [
        "竹林间坐着一位老人。",
        "院子里又走进来两个小孩。",
        "渡口走来一队士兵。",
        "屏风后站着三名护卫。",
        "雨棚下站着几个人。",
        "身边坐着客人。",
        "码头附近站着一群客人。",
    ],
)
def test_position_is_not_an_actor(line):
    assert not names(line)


@pytest.mark.parametrize(
    ("name", "action"),
    [
        ("周前", "站在岸边。"),
        ("江中", "走了两步。"),
        ("何处", "坐着不动。"),
        ("山下", "走来，向我点头。"),
        ("白露", "站着一个人发呆。"),
        ("老方", "坐在我身边。"),
    ],
)
def test_name_or_address_still_performs_its_own_action(name, action):
    assert name in names(name + action)


def test_previous_index_can_be_read_without_rewriting_saved_person():
    old = {
        "source": "local",
        "kind": "person",
        "name": "树旁",
        "evidence": [{"quote": "树旁坐着两个人。"}],
    }
    assert recheck_local_actor(old) is None and old["name"] == "树旁"
    assert recheck_local_actor(dict(old, source="model"))["name"] == "树旁"


async def test_shared_location_and_alias_do_not_merge(book):
    original = await book.append("桥下站着一位老人。", "船舱里走出来一个孩子。")
    await book.append("林宁别名桥下。", "桥下听见汽笛。", "林宁信任周前。", "周前坐在树旁。")
    await book.work()
    assert not await people(book, through=original["id"])
    visible = await people(book)
    assert {p["name"] for p in visible} == {"林宁", "周前"}
    person = next(p for p in visible if p["name"] == "林宁")
    assert "桥下" in person["aliases"]
    [hit] = (await search(book, "汽笛", person_id=person["id"]))["results"]
    assert hit["summary"] == "桥下听见汽笛"
    assert (await search(book, "船舱里"))["results"]
