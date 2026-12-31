"""The reported scope of an imported manuscript follows its visible boundaries."""

from uuid import UUID

import pytest
from test_worker import command, run_queue

from tests.editorial.conftest import finish_fixture_jobs, operation
from tests.test_transfer import assert_exports, publish_text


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
        ("第二章：薄雾。\n雨还在下。钟楼没有响。\n第五章 我看了两遍\n天晴。", "疑似章标题"),
        ("第二章：薄雾。\n雨还在下。钟楼没有响。\n第五章 读了三遍才懂\n天晴。", "疑似章标题"),
        ("第二章：薄雾。\n雨还在下。钟楼没有响。\n第五章、三卷经书\n天晴。", "疑似章标题"),
        ("第二章：薄雾。\n雨还在下。钟楼没有响。\n第五章 她看完密信，拔剑！\n雾散。", "疑似章标题"),
        (
            "第二章：薄雾。\n雨还在下。钟楼没有响。\n第五章 她看了三遍，发现了逃犯\n雾散。",
            "疑似章标题",
        ),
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


@pytest.mark.parametrize(
    "opening, first_text, break_before, heading, revelation",
    [
        ("第一章 暮霞", "雨停了。", "\n", "第二章 说的就是你！", "她慢慢抬头。"),
        ("第一章 暮霞", "雨停了。", "\n", "第二章 说的都是真话", "她慢慢抬头。"),
        ("第一章 秋江", "潮水又涨了。", "", "第２章　讲过的原来是他？", "江心浮出一片白帆。"),
        ("第一章、古寺", "寒山脚下。", "\n", "第二章、三卷天书", "石匣中有一面铜镜。"),
        ("第一章、古寺", "寒山脚下。", "\n", "第二章、三回合定胜负", "石匣中有一面铜镜。"),
        ("第一章、古寺", "寒山脚下。", "\n", "第二章、第二回合", "石匣中有一面铜镜。"),
        ("第一章、古寺", "寒山脚下。", "\n", "第二章、七卷残经", "石匣中有一面铜镜。"),
        ("第一章、古寺", "寒山脚下。", "\n", "第二章、三卷经文藏在佛像内", "石匣中有一面铜镜。"),
        (
            "第一章：旧账",
            "她找到一本收支簿。",
            "\n",
            "第二章：读了三遍才懂",
            "最后一页签的是她的字。",
        ),
        (
            "第一章：旧账",
            "她找到一本收支簿。",
            "",
            "第二章：我读了三遍，才明白",
            "最后一页签的是她的字。",
        ),
        (
            "第一章：画像",
            "林屿递来通缉令。",
            "\n",
            "第二章：她看了三遍，终于认出了逃犯",
            "捕快们扑向城门口。",
        ),
        (
            "第一章画像",
            "林屿递来通缉令。",
            "",
            "第２章画像看了三遍，终于认出了逃犯！",
            "捕快们扑向城门口。",
        ),
        (
            "第一章 初秋",
            "雨声淹没了脚步声。",
            "",
            "第二章 遗书读了三遍，才懂父亲的用意。",
            "院里停着一辆马车。",
        ),
        (
            "第一章：早春",
            "初春的雪化了。",
            "\n",
            "第二章：读了三遍才懂的家书",
            "涧水中漂来一只小船。",
        ),
        ("第一章：早春", "初春的雪化了。", "\n", "第二章：看了两遍的密信", "涧水中漂来一只小船。"),
        (
            "第一章 雾起。",
            "雨声微弱。钟楼里还藏着一封信。",
            "",
            "第二章 雾散。",
            "守门人找到了密信。",
        ),
        (
            "第一章 御驾亲征！",
            "禁军已到城门。",
            "\n",
            "第二章 他看完遗诏，拔剑！",
            "御前只剩下两名亲卫。",
        ),
    ],
)
async def test_matched_heading_series_freezes_only_the_visible_chapter_and_cut(
    manuscript, provider, opening, first_text, break_before, heading, revelation
):
    client, path, _ = manuscript
    text = (
        f"{opening}\n\n{first_text}\n{break_before}{heading}\n\n{revelation}"
        "\n第三章 雾尽。\n\n谜底揭晓。"
    )
    upload, view = await publish_text(client, path, text)
    first, second, last = view["chapters"]
    assert second["title"] == heading and not view["imports"][0]["warnings"]
    snapshot = await assert_exports(client, path, text)
    assert (await client.get(upload + "/original")).content == text.encode()
    original = (await client.get(path + "/chapters/" + first["id"])).json()
    assert snapshot["chapters"][0] == original
    blank, visible, *trailing = original["paragraphs"]
    assert blank["text"] == "" and visible["text"] == first_text
    assert [p["text"] for p in trailing] == ([""] if break_before else [])
    answer = provider.answer

    def quote_visible_text(name, payload, system):
        result = answer(name, payload, system)
        if name == "Impression":
            row = next(p for p in payload["core"] if p["text"].strip())
            result["effects"][0]["source"] = {
                "ref": row["ref"],
                "start": row["start"],
                "quote": row["text"][:5],
            }
        return result

    provider.answer = quote_visible_text
    for cut in [None, min(5, len(first_text) - 1)]:
        provider.calls.clear()
        options = {"end": {"paragraph_id": visible["id"], "offset": cut}} if cut else {}
        result = await client.post(
            path + "/reviews",
            json=command(
                scope="chapter",
                context="prefix",
                mode="reader",
                chapter_id=first["id"],
                version=1,
                **options,
            ),
        )
        assert result.status_code == 200, result.text
        review = await run_queue(client, path, result.json())
        assert review["status"] == "complete", review
        trace = (await client.get(f"{path}/reviews/{review['run_id']}/trace")).json()
        assert {p["chapter_id"] for p in trace["target"]} == {first["id"]}
        assert trace["context"] == [first["id"]]
        assert trace["target"][1]["end"] == (cut or len(first_text))
        assert review["simulation"]["evidence"][0]["paragraph_id"] == visible["id"]
        assert [call[0] for call in provider.calls] == ["Impression"]
        core = provider.calls[0][1]["core"]
        expected_core = ["", first_text[:cut]]
        if break_before and not cut:
            expected_core.append("")
        assert len(trace["target"]) == len(expected_core)
        assert [row["text"] for row in core] == expected_core
        assert all(
            word not in str(provider.calls)
            for word in (
                second["id"],
                last["id"],
                heading,
                revelation,
                "石匣",
                "铜镜",
                "读了三遍才懂",
                "才明白",
                "最后一页",
                "逃犯",
                "捕快",
                "遗书",
                "马车",
                "雾散",
                "守门人",
                "遗诏",
                "亲卫",
                "密信",
                "家书",
                "小船",
                "谜底揭晓",
            )
        )


async def test_only_an_unresolved_heading_at_the_read_endpoint_requires_an_explicit_cut(
    manuscript, provider
):
    client, path, _ = manuscript
    candidate = "第二章 讲的全是旧事"
    visible = "山路上只有一行脚印。"
    later = "云深处藏着山门。"
    text = f"第一章：回家\n{visible}\n{candidate}\n{later}\n第二章：次日\n夜雨。"
    _, view = await publish_text(client, path, text)
    first, second = (await assert_exports(client, path, text))["chapters"]
    assert len(view["imports"][0]["warnings"]) == 1
    assert first["paragraphs"][1]["text"] == candidate

    async def request(chapter, mode="reader", context="prefix", **values):
        return await client.post(
            path + "/reviews",
            json=command(
                mode=mode,
                scope="chapter",
                context=context,
                chapter_id=chapter["id"],
                version=chapter["version"],
                **values,
            ),
        )

    jobs = (await client.get(path + "/jobs")).json()
    for mode, context in [("reader", "prefix"), ("reader", "target"), ("full", "prefix")]:
        denied = await request(first, mode=mode, context=context)
        assert denied.status_code == 422 and "只读到当前选段末尾" in denied.json()["detail"]
    assert not provider.calls and (await client.get(path + "/jobs")).json() == jobs
    end = {"paragraph_id": first["paragraphs"][0]["id"], "offset": len(visible)}
    allowed = await request(first, end=end)
    review = await run_queue(client, path, allowed.raise_for_status().json())
    assert review["status"] == "complete" and not review["gaps"]
    assert [p["text"] for p in provider.calls[0][1]["core"]] == [visible]
    assert all(s not in str(provider.calls) for s in (candidate, later, "夜雨"))
    provider.calls.clear()
    other = await request(second, context="target")
    assert (await run_queue(client, path, other.raise_for_status().json()))["status"] == "complete"
    assert visible not in str(provider.calls)

    async def save(chapter, lines):
        response = await client.put(
            path + "/chapters/" + chapter["id"],
            json=operation(
                base_version=chapter["version"], title=chapter["title"], paragraphs=lines
            ),
        )
        return response.raise_for_status().json()

    moved = await save(first, list(reversed(first["paragraphs"])))
    assert (await request(moved)).status_code == 422
    replaced = await save(
        moved,
        [{**p, "text": "云散。"} if p["text"] == candidate else p for p in moved["paragraphs"]],
    )
    cleared = await request(replaced)
    assert cleared.status_code == 200
    assert (await run_queue(client, path, cleared.json()))["status"] == "partial"
