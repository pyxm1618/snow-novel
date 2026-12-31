"""The same visible correction belongs to the same chapter on both author paths."""

from uuid import UUID

import pytest
from test_worker import command, run_queue

from tests.memory.conftest import Book
from tests.memory.test_cross_chapter import numbered, verify
from tests.memory.test_r2_panels import panel_states
from tests.memory.test_r3_world import object_events
from tests.test_transfer import assert_exports, publish_text


@pytest.fixture
async def manuscript(author):
    client, path, _ = author
    return client, path, None


async def enter(book, story, upload):
    if upload:
        text = "\n\n".join(title + "\n\n" + "\n".join(lines) for title, lines in story)
        route, catalog = await publish_text(book.client, book.path, text)
        assert (await book.client.get(route + "/original")).content == text.encode()
        assert not catalog["imports"][0]["warnings"]
        chapters = (await assert_exports(book.client, book.path, text))["chapters"]
    else:
        chapters = []
        for title, lines in story:
            chapter = await numbered(book, title, *lines)
            await book.work()
            chapters.append(chapter)
    assert [c["title"] for c in chapters] == [title for title, _ in story]
    assert [[p["text"] for p in c["paragraphs"] if p["text"]] for c in chapters] == [
        lines for _, lines in story
    ]
    if upload:
        await book.work()
    return chapters


def records(view, chapter, kind):
    if kind == "object":
        return object_events(view, chapter["id"])
    if kind == "knowledge":
        return [r for r in view["knowledge"] if r["chapter_id"] == chapter["id"]]
    return [r for r in view["events"] if r["chapter_id"] == chapter["id"] and r["kind"] == kind]


@pytest.mark.parametrize("upload", [True, False], ids=["txt", "daily"])
@pytest.mark.parametrize(
    "kind,original,denial",
    [
        ("object", "第六天，唯一的紫砂壶完好无损。", "第二章所说的紫砂壶完好无损，纯属捏造。"),
        (
            "object",
            "第六天，唯一的紫砂壶完好无损。",
            "第二章所说的“第六天，唯一的紫砂壶完好无损。”是假的。",
        ),
        ("choice", "韩旭决定停船，孔越执行抛锚。", "第二章里提到的韩旭决定停船，纯属虚构。"),
        ("choice", "韩旭决定停船，孔越执行抛锚。", "第二章讲的「韩旭决定停船。」是假的。"),
        (
            "knowledge",
            "第三天，辛夷听见铜鼓响了。",
            "第２章末所写的“第三天，辛夷听见铜鼓响了。”与事实不符。",
        ),
    ],
)
async def test_matching_evidence_and_reader_scope(
    manuscript, provider, upload, kind, original, denial
):
    client, path, _ = manuscript
    owner = UUID((await client.get("auth/me")).json()["id"])
    book = Book(client, path, owner, UUID(path.split("/")[-1]))
    story = [
        ("第一章 误认", ["第一天，唯一的紫砂壶摔碎了。"]),
        ("第二章 重见", [original]),
        ("第三章 更正", [denial, "河灯飘到了下游。"]),
    ]
    first, old, last = await enter(book, story, upload)
    prefix = await book.get("/memory?through=" + old["id"])
    [early] = records(prefix, old, kind)
    assert not early["counter"] and "更正" not in str(prefix) and denial not in str(prefix)
    assert early["evidence"][0]["quote"].rstrip("。") in original
    if kind == "object":
        assert early["state"] == "intact" and prefix["alerts"][0]["kind"] == "conflict"
    elif kind == "choice":
        assert (early["decider"], early["executor"]) == ("韩旭", "孔越")
    else:
        assert early["state"] == "heard"
    for state in await panel_states(book, old):
        [row] = records(state, old, kind)
        verify(row, old, last, denial)
        assert not state["alerts"]
        if kind == "choice":
            assert row["decider"] == "" and row["executor"] == "孔越"
        else:
            assert row["state"] == ("待核" if kind == "object" else "uncertain")
    # Empty lines are physical paragraphs in a TXT upload, never evidence.
    answer = provider.answer

    def visible_source(name, payload, system):
        result = answer(name, payload, system)
        if name == "Impression":
            row = next(p for p in payload["core"] if p["text"].strip())
            result["effects"][0]["source"] = {
                "ref": row["ref"],
                "start": row["start"],
                "quote": row["text"][:5],
            }
        return result

    provider.answer = visible_source
    for current, text, context in [
        (old, original, [first, old]),
        (last, denial, [first, old, last]),
    ]:
        provider.calls.clear()
        para = next(p for p in current["paragraphs"] if p["text"] == text)
        response = await client.post(
            path + "/reviews",
            json=command(
                mode="reader",
                context="prefix",
                scope="chapter",
                chapter_id=current["id"],
                version=current["version"],
                end={"paragraph_id": para["id"], "offset": len(text)},
            ),
        )
        assert response.status_code == 200, response.text
        report = await run_queue(client, path, response.json())
        assert report["status"] == "complete" and not report["gaps"], report
        trace = await book.get(f"/reviews/{report['run_id']}/trace")
        assert trace["context"] == [c["id"] for c in context]
        assert {p["chapter_id"] for p in trace["target"]} == {current["id"]}
        assert trace["target"][-1]["end"] == len(text)
        assert report["simulation"]["evidence"][0]["paragraph_id"] == para["id"]
        seen = [p["core"] for name, p, _ in provider.calls if name == "Impression"]
        assert [[p["text"] for p in core if p["text"]] for core in seen] == [
            [p["text"] for p in c["paragraphs"] if p["text"]] for c in context[:-1]
        ] + [[text]]
        assert "河灯" not in str(provider.calls)
        if current is old:
            assert denial not in str(provider.calls) and last["id"] not in str(provider.calls)
