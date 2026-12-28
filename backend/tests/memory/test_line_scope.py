"""A pause belongs to a particular storyline and a particular part of the book."""

from .conftest import op
from .test_changes import apply
from .test_comparisons import volume
from .test_panels import suffix


async def plan(book, outline):
    catalog = await book.get()
    result = await book.client.put(
        book.path + "/profile",
        json=op(base_version=catalog["profile_version"], profile={"outline": outline}),
    )
    assert result.status_code == 200, result.text
    return await book.get("/memory")


def alerts(state, title):
    line = next(t for t in state["threads"] if t["title"] == title)
    return [a for a in state["alerts"] if a.get("scope_id") == line["id"]]


async def test_current_plan_uses_real_volume_order_and_keeps_older_actions(book):
    await volume(book, "前奏")
    active = await volume(book, "细浪")
    first = await book.append("辛叶开始清点库银。", volume=active)
    await book.append("再提起清点库银。", volume=active)
    last = await book.append("又提起清点库银。", volume=active)
    await book.work()
    for outline in (
        "第一卷清点库银暂停。第二卷恢复清点库银。",
        "第一卷暂缓清点库银，第二卷再继续。",
        "第一卷先搁置清点库银。",
        "第三卷暂停清点库银。",
        "第二卷不再暂停清点库银。",
        "第二卷先暂停清点库银，随后恢复清点库银。",
        "第二卷暂停清点库银，后来重新启动。",
        "第2章暂停清点库银。第3章重启清点库银。",
    ):
        state = await plan(book, outline)
        [alert] = alerts(state, "清点库银")
        assert alert["kind"] == "doubt" and "多次提及" in alert["title"], outline
        assert [e["quote"] for e in alert["evidence"]] == [
            "辛叶开始清点库银。",
            "再提起清点库银。",
            "又提起清点库银。",
        ]
    for outline in ("第二卷清点库银暂缓。第三卷恢复清点库银。", "本卷先搁置清点库银。"):
        state = await plan(book, outline)
        [alert] = alerts(state, "清点库银")
        assert alert["kind"] == "plan" and "暂停依据" in alert["title"]
        assert "大纲" in alert["reason"] and "清点库银" in alert["reason"]
        assert alert["evidence"][0]["chapter_id"] == first["id"]
        local = await book.get("/memory?chapter_id=" + last["id"])
        assert alerts(local, "清点库银") == [alert]
        page = await book.get(suffix(state, page=3))
        assert alerts(page, "清点库银")[0]["reason"] == alert["reason"]
        reader = await book.get("/memory?through=" + last["id"])
        assert alerts(reader, "清点库银")[0]["kind"] == "doubt"
        assert outline not in str(reader)


async def test_unclear_range_is_a_question_and_unrelated_goals_do_not_share_pauses(book):
    for line in ("修补堤坝", "寻找账簿"):
        await book.append(f"杜虹发誓{line}。", f"提起{line}。", f"再提起{line}。")
    await book.work()
    state = await plan(book, "修补堤坝先暂停。寻找账簿本卷暂缓。")
    [unknown] = alerts(state, "修补堤坝")
    assert unknown["kind"] == "doubt" and "范围" in unknown["reason"]
    assert "让位" not in unknown["summary"]
    assert len(unknown["evidence"]) == 3
    assert alerts(state, "寻找账簿")[0]["kind"] == "plan"
    state = await plan(book, "本卷修补堤坝恢复推进，寻找账簿先暂停。")
    assert alerts(state, "修补堤坝")[0]["kind"] == "doubt"
    assert alerts(state, "寻找账簿")[0]["kind"] == "plan"


async def test_real_resume_supersedes_pause_and_thread_event_corrections_rebuild_state(book):
    early = await volume(book, "江口")
    later = await volume(book, "归心")
    original = await book.append("川竹暂缓修复长桥。", volume=early)
    await book.work()
    [pause] = alerts(await book.get("/memory"), "修复长桥")
    assert pause["kind"] == "plan" and pause["evidence"][0]["chapter_id"] == original["id"]
    await book.append("川竹恢复修复长桥。", "又提起修复长桥。", "再提起修复长桥。", volume=later)
    await book.work()
    state = await plan(book, "第一卷修复长桥暂停。第二卷修复长桥重启。")
    [alert] = alerts(state, "修复长桥")
    assert alert["kind"] == "doubt"
    assert alert["evidence"][0]["quote"] == "川竹恢复修复长桥。"
    [line] = state["threads"]
    assert [e["kind"] for e in line["events"]] == ["pause", "action", "mention", "mention"]
    event_id = line["events"][1]["id"]
    paused = await apply(book, "thread_event", "edit", id=event_id, event_kind="pause")
    assert paused["threads"][0]["state"] == "暂停"
    assert alerts(paused, "修复长桥")[0]["kind"] == "plan"
    active = await apply(book, "thread_event", "edit", id=event_id, event_kind="action")
    assert active["threads"][0]["state"] != "暂停"
    assert alerts(active, "修复长桥")[0]["kind"] == "doubt"


async def test_later_action_outlives_manual_pause_but_rumour_does_not(book):
    first = await volume(book, "港口")
    late = await volume(book, "并舟")
    await book.append("郭观开始清查旧货。", volume=first)
    await book.work()
    [line] = (await book.get("/memory"))["threads"]
    await apply(book, "thread", "edit", id=line["id"], state="暂停")
    await book.append("郭观没有恢复清查旧货。", "传言：郭观恢复清查旧货。", volume=late)
    await book.work()
    waiting = await book.get("/memory")
    assert alerts(waiting, "清查旧货")[0]["kind"] == "plan"
    active = await book.append("郭观继续清查旧货，又提起清查旧货，再提起清查旧货。", volume=late)
    await book.work()
    current = await book.get("/memory")
    assert current["threads"][0]["state"] != "暂停"
    [alert] = alerts(current, "清查旧货")
    assert alert["kind"] == "doubt"
    assert [e["chapter_id"] for e in alert["evidence"]] == [active["id"]] * 3
    assert [e["quote"] for e in alert["evidence"]] == [
        "继续清查旧货",
        "又提起清查旧货",
        "再提起清查旧货",
    ]
