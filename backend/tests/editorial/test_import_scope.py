"""The reported scope of an imported manuscript follows its visible boundaries."""

from uuid import UUID

import pytest
from test_worker import command, run_queue

from tests.editorial.conftest import finish_fixture_jobs
from tests.test_transfer import publish_text


@pytest.fixture
async def manuscript(author):
    client, path, _ = author
    owner_id = UUID((await client.get("auth/me")).json()["id"])
    try:
        yield client, path, None
    finally:
        await finish_fixture_jobs(owner_id, UUID(path.split("/")[-1]))


@pytest.mark.parametrize(
    ("last", "issue"),
    [
        ("第二章：薄雾。\n雨还在下。钟楼没有响。", None),
        ("第三章：薄雾。\n雨还在下。钟楼没有响。", "缺章"),
        ("第一章：薄雾。\n雨还在下。钟楼没有响。", "重号"),
        ("第二章：薄雾。\n雨还在下。钟楼没有响。\n第三章 天明。\n雾散。", "疑似章标题"),
        ("第二章：薄雾。", "为空"),
    ],
)
async def test_whole_book_exposes_gaps_and_never_counts_empty_titles(
    manuscript, provider, last, issue
):
    client, path, _ = manuscript
    _, view = await publish_text(client, path, "第一章：长夜。\n雨还在下。钟楼没有响。\n\n" + last)
    assert len(view["chapters"]) == 2
    start = await client.post(path + "/reviews", json=command(scope="book", context="target"))
    report = await run_queue(client, path, start.json())
    assert report["status"] == ("partial" if issue else "complete"), report
    if issue:
        assert any(issue in gap for gap in report["gaps"])
    else:
        assert not report["gaps"]
    if issue == "为空":
        assert any(item["missing"] for item in report["coverage"])
    read = [p for name, p, _ in provider.calls if name == "Read"]
    assert read and all(c["title"] not in str(read) for c in view["chapters"])


async def test_only_authorized_chapters_affect_the_boundary_warning(manuscript, provider):
    client, path, _ = manuscript
    _, view = await publish_text(
        client,
        path,
        (
            "第一卷 云\n第一章：长夜。\n雨还在下。钟楼没有响。\n"
            "第二卷 风\n第一章：未明。\n雨还在下。钟楼没有响。\n第二章 远雷。\n无人出门。"
        ),
    )
    assert len(view["chapters"]) == 2
    for index in (0, 1):
        chapter = view["chapters"][index]
        for params in [
            {"scope": "volume", "volume_id": chapter["volume_id"]},
            {"scope": "chapter", "chapter_id": chapter["id"], "version": 1},
        ]:
            provider.calls.clear()
            response = await client.post(
                path + "/reviews", json=command(context="target", **params)
            )
            report = await run_queue(client, path, response.json())
            if index == 0:
                assert report["status"] == "complete" and not report["gaps"], report
                assert "远雷" not in str(provider.calls)
            else:
                assert report["status"] == "partial" and any("分章" in g for g in report["gaps"])
    # The suspect line in chapter two comes after this authorized endpoint.
    second = (await client.get(path + "/chapters/" + view["chapters"][1]["id"])).json()
    visible = second["paragraphs"][0]
    provider.calls.clear()
    requested = await client.post(
        path + "/reviews",
        json=command(
            context="target",
            scope="chapter",
            chapter_id=second["id"],
            version=second["version"],
            end={"paragraph_id": visible["id"], "offset": len(visible["text"])},
        ),
    )
    limited = await run_queue(client, path, requested.json())
    assert limited["status"] == "complete" and not limited["gaps"]
    assert "远雷" not in str(provider.calls)
