"""Versioned import boundaries. All inputs here are synthetic."""

import hashlib
from uuid import uuid4, uuid5

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app import transfer
from app.models import Upload
from app.parser import PARSER_VERSION, parse, verify_section
from tests.test_transfer import assert_exports, publish_text, start


def sections(text, version=PARSER_VERSION, encoding="utf-8"):
    raw = text.encode(encoding)
    upload = Upload(
        owner_id=uuid4(),
        book_id=uuid4(),
        filename="散页.txt",
        encoding=encoding,
        sha256=hashlib.sha256(raw).hexdigest(),
        size=len(raw),
        parser_version=version,
    )
    warnings = []
    rows = list(parse(raw, upload, warnings))
    cursor = 0
    for i, row in enumerate(rows):
        assert row.start_byte == cursor and row.end_byte > cursor and row.position == i
        assert row.parser_version == version
        verify_section(raw, row, encoding)
        if row.chapter_id:
            assert row.chapter_id == uuid5(upload.id, f"chapter:{cursor}")
        cursor = row.end_byte
    assert cursor == len(raw)
    return rows, warnings


@pytest.mark.parametrize(
    ("before", "after"),
    [("", "\n"), ("\n", ""), ("\n", "\n"), ("", ""), ("", " \t　\r\n"), ("　\r", "")],
)
@pytest.mark.parametrize(
    ("separator", "punctuation"),
    [(" ", "。"), ("　", "．"), ("：", "。"), ("—", "！"), ("", "。"), ("．", "｡")],
)
def test_consistent_numbered_headings_preserve_every_body_byte(
    before, after, separator, punctuation
):
    titles = [
        f"第{n}章{separator}{s}{punctuation}"
        for n, s in zip("一２三", ["北门", "小径", "回廊"], strict=True)
    ]
    paragraphs = ["灯笼熄灭。", "夜雨不止。", "传来脚步。"]
    text = ("\n" + before).join(
        "　" + t + "\r\n" + after + p for t, p in zip(titles, paragraphs, strict=True)
    )
    rows, warnings = sections(text)
    assert [r.title for r in rows] == titles and not warnings
    assert [[p["text"] for p in r.paragraphs if p["text"].strip()] for r in rows] == [
        [p] for p in paragraphs
    ]
    for title, row in zip(titles, rows, strict=True):
        assert row.start_byte == text.encode().index(("　" + title).encode())


@pytest.mark.parametrize(
    "sentence",
    [
        "第七章，主人公又回来了吗？",
        "第二章，他又读了一遍。",
        "第二章我翻了三遍才敢接着看。",
        "第二章 她已经读过好几遍。",
        "第二章我还记得。",
        "第二章怎么读懂？",
        "第二章请留到冬天再读！",
        "第二章里写到这场大火。",
        "书中所说的第二章 灯下。",
        "“第二章：灯下。”他读出书名。",
    ],
)
def test_chapter_references_are_not_headings_even_between_blanks(sentence):
    text = f"第一章 初见。\n\n她翻开旧书。\n\n{sentence}\n\n她合上书。"
    rows, warnings = sections(text)
    assert len(rows) == 1 and not warnings
    assert sentence in [p["text"] for p in rows[0].paragraphs]


@pytest.mark.parametrize(
    "name", ["他读完了远方的来信", "我记得风吹过山脊", "你看完了落日", "她翻过山口"]
)
@pytest.mark.parametrize("separator,ending", [(" ", ""), ("　", "。"), ("：", ""), ("", "")])
def test_numbered_titles_can_describe_actions_with_their_own_objects(name, separator, ending):
    titles = [
        f"第{n}章{separator}{text}{ending}"
        for n, text in zip("一二三", ["清晨", "石桥", name], strict=True)
    ]
    text = "\n\n".join(
        title + "\n" + line
        for title, line in zip(titles, ["晨雾。", "暮色。", "灯灭。"], strict=True)
    )
    rows, warnings = sections(text)
    assert [r.title for r in rows] == titles and not warnings
    assert rows[-1].start_byte == text.encode().index(titles[-1].encode())
    assert all("灯灭" not in str(row.paragraphs) for row in rows[:-1])


@pytest.mark.parametrize(
    "sentence",
    ["第三章，读完再看。", "第三章 他读过五遍。", "第三章我还记得。", "第三章里写到了山口。"],
)
def test_chapter_as_the_topic_of_a_comment_is_not_a_heading(sentence):
    text = f"第一章 院子\n雾。\n\n第二章 庭前\n她翻开书。\n\n{sentence}\n\n她放下书。"
    rows, warnings = sections(text)
    assert len(rows) == 2 and not warnings
    assert sentence in [p["text"] for p in rows[1].paragraphs]


def test_unmatched_compact_period_title_is_not_silently_merged():
    line = "第四章灯灭。"
    text = "第一章：船票。\n海风。\n" + line + "\n\n天亮。"
    rows, warnings = sections(text)
    assert len(rows) == 1 and line in [p["text"] for p in rows[0].paragraphs]
    assert (
        len(warnings) == 1
        and "分隔" in warnings[0]
        and f"字节 {text.encode().index(line.encode())}" in warnings[0]
    )
    assert rows[0].parts["boundary_issue"] is True


def test_other_chapter_reference_does_not_override_a_parallel_title():
    rows, warnings = sections("第一章 竹影。\n他重读了第七章。\n第二章 海风。\n天空暗了。")
    assert [r.title for r in rows] == ["第一章 竹影。", "第二章 海风。"] and not warnings


def test_ambiguous_short_clause_is_located_in_the_original_encoding():
    prefix = "第一章 见面。\r\n风起。\r\n\r\n"
    uncertain = "第二章 回来，天明。"
    rows, warnings = sections(prefix + uncertain + "\n　\n雨停。", encoding="gb18030")
    assert len(rows) == 1 and uncertain in [p["text"] for p in rows[0].paragraphs]
    assert (
        len(warnings) == 1
        and f"字节 {len(prefix.encode('gb18030'))}" in warnings[0]
        and "标点" in warnings[0]
    )


async def test_adjacent_period_titles_have_distinct_versions_and_lossless_exports(author):
    client, book, _ = author
    text = "\ufeff第一卷 西窗\n　第一回 夜半。\r\n　 \r\n灯光。\r第二回 梦醒。\n\n雨声。\r\n第三回 晴日。\n\n长路。"
    upload, view = await publish_text(client, book, text)
    titles = ["第一回 夜半。", "第二回 梦醒。", "第三回 晴日。"]
    assert [c["title"] for c in view["chapters"]] == titles and not view["imports"][0]["warnings"]
    snapshot = await assert_exports(client, book, text)
    second = snapshot["chapters"][1]
    assert [p["text"] for p in second["paragraphs"]] == ["", "雨声。"]
    path = book + "/chapters/" + second["id"]
    saved = await client.put(
        path,
        json={
            "operation_id": str(uuid4()),
            "base_version": 1,
            "title": second["title"],
            "paragraphs": [second["paragraphs"][0], {**second["paragraphs"][1], "text": "雪声。"}],
        },
    )
    assert saved.json()["version"] == 2
    await assert_exports(client, book, text.replace("雨声。", "雪声。"))
    restored = await client.post(
        path + "/restore", json={"operation_id": str(uuid4()), "base_version": 2, "version": 1}
    )
    assert restored.json()["version"] == 3
    await assert_exports(client, book, text)
    assert (await client.get(upload + "/original")).content == text.encode()


@pytest.mark.parametrize("old_version", [2, 3, 4, 5, 6])
async def test_legacy_partial_upload_keeps_its_original_boundaries(
    author, monkeypatch, old_version
):
    client, book, _ = author
    text = "第一章 天明。\n\n路上有雪。\n第二章 醒来。\n\n檐下有水。\n"
    if old_version == 5:
        text += "\n第三章 你记得远处的钟声\n月光。\n"
    if old_version == 6:
        text += "\n第三章 她看完账册，关了店门\n月光。\n"
    text += "".join(f"第{i}章 回忆\n雨。\n" for i in range(3, 106))
    raw = text.encode()
    expected, _ = sections(text, old_version)
    stage_batch = transfer.stage_batch
    recorded = []

    async def interrupt(request, item, rows, source):
        await stage_batch(request, item, rows, source)
        recorded.extend(r.model_dump() for r in rows)
        raise SQLAlchemyError("interrupted after first committed batch")

    with monkeypatch.context() as patch:
        patch.setattr(transfer, "PARSER_VERSION", old_version)
        patch.setattr(transfer, "stage_batch", interrupt)
        upload, _ = await start(client, book, raw)
        assert (await client.put(upload + "/chunks/0", content=raw)).status_code == 200
        assert (
            await client.post(upload + "/publish", json={"catalog_version": 0})
        ).status_code == 503
    assert len(recorded) == 100 and all(r["parser_version"] == old_version for r in recorded)
    assert transfer.PARSER_VERSION == 7
    resumed = await client.post(upload + "/publish", json={"catalog_version": 0})
    assert resumed.status_code == 200 and resumed.json()["parser_version"] == old_version
    assert (
        await client.post(upload + "/publish", json={"catalog_version": 0})
    ).json() == resumed.json()
    assert len(expected) == (105 if old_version >= 5 else 104)
    if old_version == 5:
        assert "第三章 你记得远处的钟声" in [p["text"] for p in expected[1].paragraphs]
    if old_version == 6:
        assert "第三章 她看完账册，关了店门" in [p["text"] for p in expected[1].paragraphs]
    snapshot = await assert_exports(client, book, text)
    assert [c["title"] for c in snapshot["chapters"]] == [r.title for r in expected]
    assert (await client.get(upload + "/original")).content == raw


@pytest.mark.parametrize(
    "title",
    ["第二章 她看完画册，悄悄离席", "第二章　他念完誓词，收起笔", "第二章 我读完手稿，独自上路"],
)
def test_two_actions_form_a_numbered_title_without_leaking_into_prior_prose(title):
    source = "第一章 风起\n\n客栈里无人。\n\n" + title + "\n\n门前停着马车。"
    rows, warnings = sections(source)
    assert [r.title for r in rows] == ["第一章 风起", title] and not warnings
    assert title not in str(rows[0].paragraphs) and "马车" not in str(rows[0].paragraphs)


@pytest.mark.parametrize(
    "line",
    ["第二章，读完再看。", "第二章 我读过三遍，却还没有读懂。", "第二章 她读完了，才去找书。"],
)
def test_a_comment_on_reading_a_chapter_is_still_prose(line):
    rows, _ = sections("第一章 风起\n\n客栈里无人。\n\n" + line + "\n\n门外有人。")
    assert len(rows) == 1 and line in [p["text"] for p in rows[0].paragraphs]
