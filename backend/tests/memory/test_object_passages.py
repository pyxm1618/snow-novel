"""Independent scenes for material changes, ellipsis and a retrospective relative clause."""

import pytest

from app.memory.local import extract

from .conftest import op
from .test_r2_panels import panel_states

SETUP = "第三天深夜，江松将琉璃药瓶搁在炉旁。"
LOSS = SETUP + "忽然炉盖翻落。瓶被压成了碎片。"
SAFE = SETUP + "他关上炉门，原封不动地收起了药瓶。"
FOUND = "第四天清晨。江松掏出昨晚亲自打碎的那只琉璃药瓶，依然完整无缺。"
REVISED = "第四天清晨。江松捧起一直保管的琉璃药瓶。"


def assertions(*lines):
    chapter = {
        "id": "chapter",
        "version": 2,
        "paragraphs": [{"id": str(i), "text": line} for i, line in enumerate(lines)],
    }
    return [(r["name"], r["state"]) for r in extract(chapter) if r["kind"] == "object"]


@pytest.mark.parametrize(
    ("line", "state"),
    [
        ("它碎成了两半。", "destroyed"),
        ("药瓶已磨成粉末。", "destroyed"),
        ("瓶被打碎了。", "destroyed"),
        ("它仍是完好的。", "intact"),
        ("它已修复。", "restored"),
        ("店主粘好了琉璃药瓶。", "restored"),
    ],
)
def test_resolution_needs_a_compatible_local_antecedent(line, state):
    assert assertions(SETUP + line) == [("琉璃药瓶", state)]


def test_no_future_or_cross_paragraph_binding_and_no_adverb_as_a_noun():
    assert not assertions("仍是完好无损。", "它已碎成两半。" + SETUP)
    assert not assertions(SETUP, "它被打碎了。")
    assert not assertions(SETUP + "江松又拿起蓝瓷药瓶。它被打碎了。")
    assert not assertions(SETUP + "江松又拿起蓝瓷药瓶。瓶碎成粉末。")


async def test_current_sources_survive_each_edit_restore_and_prefix_read(book):
    early = await book.append(LOSS)
    await book.work()
    assert not (await book.get("/memory"))["alerts"]
    late = await book.append(FOUND)
    early_version, late_version = early["version"], late["version"]

    async def review(expect):
        await book.work()
        for chapter in [late, early]:
            for state in await panel_states(book, chapter):
                if not expect:
                    assert not state["alerts"]
                    continue
                [alert] = state["alerts"]
                assert alert["kind"] == "conflict" and expect in alert["title"]
                assert len(alert["evidence"]) == 2
                for witness, source in zip(alert["evidence"], [early, late], strict=True):
                    [p] = source["paragraphs"]
                    assert witness["chapter_id"] == source["id"]
                    assert witness["version"] == source["version"]
                    assert witness["paragraph_id"] == p["id"]
                    assert (
                        p["text"][witness["start"] : witness["end"]]
                        == witness["quote"]
                        == p["text"]
                    )
        for suffix in [
            f"through={early['id']}",
            f"through={late['id']}&paragraph_id={late['paragraphs'][0]['id']}&offset=6",
        ]:
            cut = await book.get("/memory?" + suffix)
            assert not cut["alerts"] and "亲自打碎" not in str(cut)

    async def restore(chapter, version):
        response = await book.client.post(
            book.path + "/chapters/" + chapter["id"] + "/restore",
            json=op(base_version=chapter["version"], version=version),
        )
        assert response.status_code == 200
        return response.json()

    await review("毁坏后又完好")
    early = await book.save(early, SAFE)
    await review("原样收好")
    late = await book.save(late, REVISED)
    await review(None)
    late = await restore(late, late_version)
    await review("原样收好")
    early = await restore(early, early_version)
    await review("毁坏后又完好")


@pytest.mark.parametrize(
    "line",
    [
        FOUND.replace("江松", "蔡云"),
        FOUND.replace("第四天", "第八天"),
        FOUND.replace("第四天", "第二天"),
        FOUND.replace("昨晚", "前晚"),
        FOUND.replace("亲自", "别人"),
        FOUND.replace("打碎", "险些打碎"),
        FOUND.replace("清晨。", "清晨。据说"),
        FOUND.replace("清晨。", "清晨。赶车人回忆，"),
        FOUND.replace("完整无缺", "并非完整无缺"),
        FOUND.replace("完整无缺。", "完整无缺的消息是假的。"),
        FOUND.replace("完整无缺。", "完整无缺？"),
        FOUND.replace("那只", "另一只"),
        FOUND.replace("琉璃药瓶", "琉璃药瓶的复制品"),
        "“" + FOUND + "”",
        FOUND + "那是一句谎话。",
        "第四天清晨。江松掏出新换的琉璃药瓶，依然完整无缺。",
    ],
)
async def test_storage_alone_is_not_disproof_of_another_event(book, line):
    await book.append(SAFE)
    late = await book.append(line)
    await book.work()
    for state in await panel_states(book, late):
        assert not state["alerts"]


@pytest.mark.parametrize(
    "intervening",
    ["江松修好了琉璃药瓶。", "琉璃药瓶被粘好了。", "江松摔碎了琉璃药瓶。"],
)
async def test_a_further_change_prevents_a_storage_contradiction(book, intervening):
    await book.append(SAFE)
    await book.append(intervening)
    late = await book.append(FOUND)
    await book.work()
    for state in await panel_states(book, late):
        assert not any("原样收好" in alert["title"] for alert in state["alerts"])


@pytest.mark.parametrize("change", ["它并没有被压成粉末。", "据说它碎了。", "“它摔碎了。”"])
async def test_reported_or_denied_damage_cannot_support_an_alert(book, change):
    await book.append(SETUP + change)
    late = await book.append(FOUND)
    await book.work()
    for state in await panel_states(book, late):
        assert not state["alerts"]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (LOSS, FOUND.replace("江松", "徐冬")),
        (LOSS.replace("深夜，", "深夜，东库里，"), FOUND.replace("清晨。", "清晨。西库里，")),
        (LOSS, FOUND.replace("那只", "另一只")),
        (LOSS, FOUND.replace("那只", "新制的那只")),
        (LOSS, FOUND.replace("清晨。", "清晨。据传")),
        (LOSS, FOUND.replace("清晨。", "清晨。她记得")),
        (LOSS, FOUND.replace("第四天", "第二天")),
        (LOSS, FOUND.replace("昨晚", "前晚")),
    ],
)
async def test_actor_place_and_calendar_are_independent_checks(book, first, second):
    await book.append(first)
    last = await book.append(second)
    await book.work()
    for state in await panel_states(book, last):
        assert not any(r["kind"] == "conflict" for r in state["alerts"])
