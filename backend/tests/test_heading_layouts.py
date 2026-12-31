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


@pytest.mark.parametrize("old_version", range(2, 14))
async def test_legacy_partial_upload_keeps_its_original_boundaries(
    author, monkeypatch, old_version
):
    client, book, _ = author
    text = "第一章 天明。\n\n路上有雪。\n第二章 醒来。\n\n檐下有水。\n"
    if old_version == 5:
        text += "\n第三章 你记得远处的钟声\n月光。\n"
    if old_version == 6:
        text += "\n第三章 她看完账册，关了店门\n月光。\n"
    if old_version == 7:
        text += "\n第三章 她看完账册，关了店门！\n\n月光。\n"
    if old_version == 8:
        text += "\n第三章：看了两遍的密信\n\n小船。\n"
    if old_version == 9:
        text += "\n第三章：她看了三遍，终于认出了逃犯\n\n捕快。\n"
    if old_version == 10:
        text += "\n第三章：读了三遍才懂\n\n最后一页。\n"
    if old_version == 11:
        text += "\n第三章、三卷天书\n\n石匣。\n"
    if old_version == 12:
        text += "\n第二章所说的紫砂壶完好无损，纯属捏造。\n雪。\n"
    if old_version == 13:
        text += "\n第三章 说的就是你！\n\n岸上。\n"
    text += "".join(f"第{i}章 回忆\n雨。\n" for i in range(3, 106))
    if old_version == 11:
        text += "\n第106章、第二回合\n\n铜镜。"
    if old_version == 12:
        text += "\n第二章提到的木桥早已坍塌，与事实不符。\n雨。"
    if old_version == 13:
        text += "\n第106章里的那座桥，早就被洪水冲毁了。\n风。"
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
    assert transfer.PARSER_VERSION == 14
    resumed = await client.post(upload + "/publish", json={"catalog_version": 0})
    assert resumed.status_code == 200 and resumed.json()["parser_version"] == old_version
    assert (
        await client.post(upload + "/publish", json={"catalog_version": 0})
    ).json() == resumed.json()
    if old_version == 13:
        current, _ = sections(text)
        assert len(expected) == len(current) == 106
        assert "第三章 说的就是你！" in [p["text"] for p in recorded[1]["paragraphs"]]
        assert current[2].title == "第三章 说的就是你！"
        assert expected[-1].title == "第106章里的那座桥，早就被洪水冲毁了。"
        assert expected[-1].title in [p["text"] for p in current[-1].paragraphs]
    elif old_version == 12:
        assert len(expected) == 107 and len(sections(text)[0]) == 105
        assert recorded[2]["title"] == "第二章所说的紫砂壶完好无损，纯属捏造。"
        assert expected[-1].title == "第二章提到的木桥早已坍塌，与事实不符。"
    else:
        assert len(expected) == (105 if old_version >= 5 else 104)
    if old_version == 5:
        assert "第三章 你记得远处的钟声" in [p["text"] for p in expected[1].paragraphs]
    if old_version == 6:
        assert "第三章 她看完账册，关了店门" in [p["text"] for p in expected[1].paragraphs]
    if old_version == 7:
        assert "第三章 她看完账册，关了店门！" in [p["text"] for p in expected[1].paragraphs]
        assert len(sections(text)[0]) == len(expected) + 1
    if old_version == 8:
        assert "第三章：看了两遍的密信" in [p["text"] for p in expected[1].paragraphs]
        assert len(sections(text)[0]) == len(expected) + 1
    if old_version == 9:
        assert "第三章：她看了三遍，终于认出了逃犯" in [p["text"] for p in expected[1].paragraphs]
        assert len(sections(text)[0]) == len(expected) + 1
    if old_version == 10:
        assert "第三章：读了三遍才懂" in [p["text"] for p in expected[1].paragraphs]
        assert len(sections(text)[0]) == len(expected) + 1
    if old_version == 11:
        assert "第三章、三卷天书" in [p["text"] for p in recorded[1]["paragraphs"]]
        assert "第106章、第二回合" in [p["text"] for p in expected[-1].paragraphs]
        assert len(sections(text)[0]) == len(expected) + 2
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


@pytest.mark.parametrize("stop", ["。", "！", "？", "!", "?", "．"])
def test_paired_compound_titles_respect_the_second_chapter_boundary(stop):
    heading = "第二章 她看完来信，推开窗" + stop
    text = "第一章 夜深！\n\n风起。\n\n" + heading + "\n\n远处的火光。"
    rows, warnings = sections(text)
    assert not warnings and [r.title for r in rows] == ["第一章 夜深！", heading]
    assert "火光" not in str(rows[0].paragraphs)
    old, _ = sections(text, 7)
    assert len(old) == 1
    prose = text.replace(heading, "第二章 她读过两遍，却未读懂" + stop)
    assert len(sections(prose)[0]) == 1


@pytest.mark.parametrize(
    "first, heading, blank_before, blank_after",
    [
        ("第一章 御驾亲征！", "第二章 他看完遗诏，拔剑！", "\n", "\n"),
        ("第一章 御驾亲征！", "第二章 他收起遗诏，拔剑！", "\n", "\n"),
        ("第一章 御驾亲征", "第二章：他看完遗诏，拔剑！", "", ""),
        ("第一章 御驾亲征", "第二章 他看完遗诏，拔剑！", "", ""),
        ("第一章 御驾亲征", "第２章　沈离看完来信；关门。", "　\r\n", ""),
        ("第一章 御驾亲征？", "第二回 众将收起军旗、退回营中？", "", "\t　\n"),
        ("第一章 御驾亲征", "第二章 他回头看，火光冲天！", "\n", ""),
        ("第一章 御驾亲征", "第二章 等读完书信,再读奏折!", "\n", ""),
        ("第一章 御驾亲征。", "第二章 她写完密信，读了两遍。", "", "\n"),
        ("第一章御驾亲征", "第二章他看完密信，拔剑！", "\n", "\n"),
    ],
)
def test_compound_headings_follow_numbering_and_layout(first, heading, blank_before, blank_after):
    prefix = f"{first}\r\n风起。\r\n{blank_before}"
    rows, warnings = sections(prefix + "　" + heading + "\r\n" + blank_after + "亲卫。")
    assert not warnings and [r.title for r in rows] == [first, heading]
    assert rows[1].start_byte == len(prefix.encode())
    assert "亲卫" not in str(rows[0].paragraphs)


@pytest.mark.parametrize("heading", ["第四章 他看完密信，拔剑！", "第四章：都尉收起密信，拔剑！"])
def test_compound_heading_at_eof_still_reports_numbering_gaps(heading):
    rows, warnings = sections("第一章 朝露\n风起。\n\n" + heading)
    assert len(warnings) == 1 and "缺章" in warnings[0]
    assert [r.title for r in rows] == ["第一章 朝露", heading]
    assert rows[1].parts["boundary_issue"]


@pytest.mark.parametrize(
    "line",
    [
        "第二章，我翻了三遍才敢往下看。",
        "第二章 她读完了，才去找书。",
        "第二章 沈离看过两遍，却还记得。",
        "第二章 沈离看过两遍。",
        "第二章 我已经读懂了，不用再讲。",
        "第二章：她读了两遍，还是不懂！",
        "第二章　我翻到末页，发现只剩白纸。",
        "第二章 里的故事，谁还记得？",
        "第二章 我看完，才敢出门。",
        "第二章 他读过三遍，却未读懂",
    ],
)
def test_chapter_as_topic_is_prose_even_in_a_series_of_punctuated_titles(line):
    rows, warnings = sections(f"第一章 夜深！\n\n起风了。\n\n{line}\n\n灯灭。")
    assert len(rows) == 1 and not warnings
    assert line in [p["text"] for p in rows[0].paragraphs]


def test_unmatched_compound_heading_has_a_located_gap():
    prefix = "第一章：启程\n山中起雾。\n"
    heading = "第五章 她看完密信，拔剑！"
    rows, warnings = sections(prefix + heading + "\n下山。")
    assert len(rows) == 1 and rows[0].parts["boundary_issue"]
    assert len(warnings) == 1 and f"字节 {len(prefix.encode())} 处" in warnings[0]
    assert heading in [p["text"] for p in rows[0].paragraphs]


@pytest.mark.parametrize(
    "phrase",
    [
        "读了三遍才懂的家书",
        "看了两遍的密信",
        "她读过３遍仍不懂的旧诗",
        "翻到第十二页的密约",
        "我写了２次的名字",
        "翻到末页时的惊雷",
        "读了十2遍的歌谣",
        "他读了两遍家书，才肯启程",
        "读过三回的信，终于寄出",
        "我写完的故事",
    ],
)
@pytest.mark.parametrize(
    "separator,stop,gap",
    [("：", "", "\n"), ("　", "！", "　\r\n"), (" ", "。", ""), ("—", "?", "")],
)
def test_reading_phrase_inside_a_title_is_not_a_comment(phrase, separator, stop, gap):
    title = f"第２章{separator}{phrase}{stop}"
    prefix = f"第一章{separator}早春\n初春的雪化了。\n{gap}"
    text = prefix + f"　{title}\n{gap}涧水中漂来一只小船。"
    rows, warnings = sections(text)
    assert not warnings and [r.title for r in rows] == [f"第一章{separator}早春", title]
    assert rows[1].start_byte == len(prefix.encode())
    assert "小船" not in str(rows[0].paragraphs) and "小船" in str(rows[1].paragraphs)


@pytest.mark.parametrize(
    "line",
    [
        "第二章，我读了三遍才明白。",
        "第２章 她已经读过３遍了。",
        "第二章 他翻到第十2页，却没看完。",
        "第二章 我看了2遍还是没读懂。",
        "第二章我翻了好几遍才敢接着看。",
        "第二章 她写了两次，终于写完。",
    ],
)
def test_complete_comments_on_chapter_counts_and_page_positions_stay_prose(line):
    rows, warnings = sections(f"第一章 早春\n初春的雪化了。\n\n{line}\n\n我合上书。")
    assert not warnings and len(rows) == 1
    assert line in [p["text"] for p in rows[0].paragraphs]


def test_volume_boundaries_gaps_and_mixed_numbers_survive_reading_phrases():
    text = (
        "第一卷：读了三遍的书\n第一回：翻到第３页的谜底\n雪。\n\n"
        "第３回　看了两遍的密信\n风。\n第二卷：我写了两次的信\n"
        "第一章：读了3遍才懂的家书\n雨。\n\n第零2章 读了两遍的遗书\n雾。"
    )
    rows, warnings = sections(text)
    assert [r.parts["kind"] for r in rows] == ["卷", "回", "回", "卷", "章", "章"]
    assert rows[1].volume_id == rows[2].volume_id != rows[4].volume_id == rows[5].volume_id
    assert len(warnings) == 2 and "缺章" in warnings[0] and "混用" in warnings[1]
    for row, warning in zip([rows[2], rows[5]], warnings, strict=True):
        assert row.parts["boundary_issue"] and f"字节 {row.start_byte} 处" in warning


@pytest.mark.parametrize("candidate", ["第五章 我看了两遍", "第五章 我翻到第１２页"])
def test_unresolved_reading_reference_has_a_byte_location_and_coverage_gap(candidate):
    prefix = "第一章：早春\n初春的雪化了。\n"
    rows, warnings = sections(prefix + candidate + "\n雪停了。")
    assert len(rows) == 1 and rows[0].parts["boundary_issue"]
    assert candidate in [p["text"] for p in rows[0].paragraphs]
    assert len(warnings) == 1 and f"字节 {len(prefix.encode())} 处" in warnings[0]


@pytest.mark.parametrize(
    "phrase", ["读了三遍，才懂的家书", "翻到第2页，失踪的画", "看了两遍，仍旧认不出的脸"]
)
@pytest.mark.parametrize("separator, stop", [("：", ""), (" ", "。"), ("　", "！")])
def test_count_followed_by_a_separate_title_clause_preserves_the_boundary(phrase, separator, stop):
    heading = f"第二章{separator}{phrase}{stop}"
    rows, warnings = sections(f"第一章：落日\n雪。\n\n{heading}\n\n小船。")
    assert [r.title for r in rows] == ["第一章：落日", heading] and not warnings
    assert "小船" not in str(rows[0].paragraphs)


@pytest.mark.parametrize(
    "phrase",
    [
        "她看了三遍，终于认出了逃犯",
        "画像看了三遍，终于认出了逃犯",
        "遗书读了三遍，才懂父亲的用意",
        "她读了两遍，还是不懂父亲的用意",
        "我看完了，却没有说出他的名字",
        "我看完，才敢拔剑",
        "她读完，才去报官",
        "我翻到第２页；天边亮起了火光",
        "她读过，风将纸灰吹出去",
        "她已经写了3次,这次终于签上了真名",
        "她看了两遍才敢向他表白",
        "她走了两遍，还是不懂",
        "两声鼓响，第三次退兵",
    ],
)
@pytest.mark.parametrize(
    "separator,stop,before,after",
    [
        ("：", "", "\n", "\n"),
        (" ", "。", "", ""),
        ("", "！", "", "　\r\n"),
        ("—", "？", "", ""),
        ("、", "！", "", ""),
        ("　", "!", "\r\n", ""),
    ],
)
def test_a_numbered_title_depends_on_the_whole_line(phrase, separator, stop, before, after):
    first = f"第一章{separator}画像"
    title = f"第２章{separator}{phrase}{stop}"
    prefix = f"{first}\n林屿递来通缉令。\n{before}"
    rows, warnings = sections(prefix + "　" + title + "\r\n" + after + "捕快们扑向城门口。")
    assert [row.title for row in rows] == [first, title] and not warnings
    assert rows[1].start_byte == len(prefix.encode())
    assert "城门口" not in str(rows[0].paragraphs) and "城门口" in str(rows[1].paragraphs)


@pytest.mark.parametrize(
    "line",
    [
        "第七章，我翻了三遍才敢往下看。",
        "第二章：她读了两遍，还是不懂！",
        "第２章：我翻到第十页，仍然没读懂。",
        "第二章　我看完了，才敢往下翻。",
        "第二章—沈离读了两次，仍然不解",
        "第二章：她读过三遍，却没有读懂",
    ],
)
def test_complete_chapter_comments_survive_matching_layout(line):
    text = f"第一章：画像\n她打开了书。\n\n{line}\n\n她合上了书。"
    rows, warnings = sections(text)
    assert not warnings and len(rows) == 1
    assert line in [p["text"] for p in rows[0].paragraphs]


def test_volume_and_long_title_boundaries_match_the_editable_title_limit():
    first = "第一回她读过，后来又把它忘了。"
    second = "第二回她看了三遍，" + "风" * 246 + "！"
    assert len(second) == 256
    volume = "第一卷：她翻到末页，纸鹤飞向远方"
    text = f"{volume}\r{first}\n晨光。\n{second}\n夜雨。"
    rows, warnings = sections(text)
    assert [r.title for r in rows] == [volume, first, second] and not warnings
    assert rows[0].volume_id == rows[1].volume_id == rows[2].volume_id
    assert "夜雨" not in str(rows[1].paragraphs)


@pytest.mark.parametrize(
    "candidate",
    [
        "第五章 她看了三遍，终于认出了逃犯",
        "第五章她读完了，独自启程！",
        "第二章：" + "无" * 253,
        "第二章：走了。她再也没回来。",
    ],
)
def test_conflicting_title_signals_cannot_silently_extend_a_chapter(candidate):
    prefix = "第一章：近岸\r\n夜深。\r\n"
    rows, warnings = sections(prefix + candidate + "\n脚步声。", encoding="gb18030")
    assert len(rows) == 1 and candidate in [p["text"] for p in rows[0].paragraphs]
    assert rows[0].parts["boundary_issue"]
    assert len(warnings) == 1 and f"字节 {len(prefix.encode('gb18030'))} 处" in warnings[0]


@pytest.mark.parametrize(
    "phrase",
    [
        "读了三遍才懂",
        "我读了三遍，才明白",
        "翻到第２页才懂",
        "她看了几遍，终于理解",
        "看了两次，还是不懂",
        "写过3回才记得",
        "读完，才明白",
        "读了三遍的信",
        "重逢",
    ],
)
@pytest.mark.parametrize(
    "separator,before,after,stop",
    [
        ("：", "\n", "\n", ""),
        ("—", "", "", "！"),
        ("　", "　\r\n", "", ""),
        ("", "", "", "。"),
    ],
)
def test_standalone_result_phrases_follow_the_numbered_series(
    phrase, separator, before, after, stop
):
    first = f"第一章{separator}旧账"
    second = f"第２章{separator}{phrase}{stop}"
    prefix = f"{first}\n她找到一本收支簿。\n{before}"
    rows, warnings = sections(prefix + second + "\n" + after + "最后一页签的是她的字。")
    assert not warnings and [row.title for row in rows] == [first, second]
    assert rows[1].start_byte == len(prefix.encode())
    assert "签的是" not in str(rows[0].paragraphs) and "签的是" in str(rows[1].paragraphs)


@pytest.mark.parametrize(
    "line",
    [
        "第七章、第八章和结局都被删了。",
        "第二章、第三章、第四章都要重写。",
        "第２回、 第三回是他写的。",
        "第二卷、三卷都已售罄。",
        "第二章和第三章写完了吗？",
        "第二章至第４章都读过了。",
    ],
)
def test_enumerations_refer_to_chapters_even_on_own_lines(line):
    text = f"第一章、校书\n给作者的批注如下。\n\n{line}\n\n她按下发送键。"
    rows, warnings = sections(text)
    assert len(rows) == 1 and not warnings
    assert line in [p["text"] for p in rows[0].paragraphs]


def test_unmatched_result_phrase_has_a_located_gap():
    prefix = "第一章：旧账\n她找到一本收支簿。\n"
    line = "第五章 我看了三遍，才明白"
    rows, warnings = sections(prefix + line + "\n夜深。")
    assert len(rows) == 1 and rows[0].parts["boundary_issue"]
    assert line in [p["text"] for p in rows[0].paragraphs]
    assert len(warnings) == 1 and f"字节 {len(prefix.encode())} 处" in warnings[0]


@pytest.mark.parametrize(
    "title",
    [
        "第二章、三卷天书",
        "第二章、三回合定胜负",
        "第二章、第二回合",
        "第二章、七卷残经",
        "第二章、第三次交锋",
        "第二章、三日之约",
        "第二章、三卷经文藏在佛像内",
    ],
)
def test_measures_in_a_title_do_not_extend_the_first_chapter(title):
    prefix = "第一章、古寺\n\n寒山脚下。\n\n"
    rows, warnings = sections(prefix + title + "\n\n石匣中有一面铜镜。")
    assert not warnings and [row.title for row in rows] == ["第一章、古寺", title]
    assert rows[0].end_byte == rows[1].start_byte == len(prefix.encode())
    assert [p["text"] for p in rows[0].paragraphs] == ["", "寒山脚下。", ""]
    assert rows[1].paragraphs[-1]["text"] == "石匣中有一面铜镜。"


@pytest.mark.parametrize(
    "first,second",
    [
        ("第一回、听雨", "第２回、第二回合！"),
        ("第一章、听雨", "第二章、３章约法"),
        ("第一章、听雨", "第二章、 第 三 回首望故乡"),
        ("第一章、听雨", "第二章、三卷天书，四方来客。"),
        ("第一章、听雨", "第二章、两回生死。"),
        ("第一章、听雨", "第二章、三卷经书"),
        ("第一章、听雨", "第二章、三卷被遗忘的史书"),
        ("第一章、听雨", "第二章、三卷都市传说"),
        ("第一章、听雨", "第二章、三卷都市传说。"),
        ("第一章、听雨", "第二章、四卷里藏着一把刀"),
    ],
)
def test_numbered_phrases_respect_parallel_titles_without_blank_lines(first, second):
    rows, warnings = sections(f"{first}\n雨声。\n{second}\n雪落。")
    assert not warnings and [row.title for row in rows] == [first, second]
    assert rows[0].paragraphs[-1]["text"] == "雨声。"
    assert rows[1].paragraphs[0]["text"] == "雪落。"


@pytest.mark.parametrize(
    "line",
    [
        "第二章、三卷都已售罄。",
        "第二章、第三章都被我删了。",
        "第二章、第三回、第四卷",
        "第二章、第３章",
        "第二章、三章、四章。",
        "第二章，第三章均有错字。",
        "第二章及第三卷已读完。",
        "第二章、第三章我读过三遍。",
        "第二章、第三章，作者都改过。",
        "第二章、第三章讲的是往事。",
        "第二章、第三章写得不错",
        "第二章、第三章里写到了山口。",
        "第二章、第三章可以合并。",
        "第二章、第三章他没读。",
        "第二章、第三章有问题。",
    ],
)
def test_complete_lists_and_shared_predicates_stay_in_the_first_chapter(line):
    text = f"第一章、古寺\n\n寒山脚下。\n\n{line}\n\n她看完了批注。"
    rows, warnings = sections(text)
    assert len(rows) == 1 and not warnings
    assert line in [p["text"] for p in rows[0].paragraphs]


def test_volume_title_and_list_have_distinct_boundaries():
    text = (
        "第一卷、三卷手稿\n第一回、造访\n雪停了。\n\n第二卷、第三卷均需修改。\n\n"
        "第二卷、三卷经书\n第一回、重逢\n天明。"
    )
    rows, warnings = sections(text)
    assert not warnings
    assert [r.title for r in rows] == [
        "第一卷、三卷手稿",
        "第一回、造访",
        "第二卷、三卷经书",
        "第一回、重逢",
    ]
    assert rows[0].volume_id == rows[1].volume_id != rows[2].volume_id == rows[3].volume_id
    assert "第二卷、第三卷均需修改。" in [p["text"] for p in rows[1].paragraphs]


@pytest.mark.parametrize(
    "line", ["第五章、三卷经书", "第二章及第三回合", "第二章、第三章、第四章风波"]
)
def test_unclear_numbered_phrases_leave_a_located_coverage_gap(line):
    prefix = "第一章 旧信\r\n夜深。\r\n"
    rows, warnings = sections(prefix + line + "\r\n雨声。", encoding="gb18030")
    assert len(rows) == 1 and rows[0].parts["boundary_issue"]
    assert line in [p["text"] for p in rows[0].paragraphs]
    assert len(warnings) == 1 and f"字节 {len(prefix.encode('gb18030'))} 处" in warnings[0]
