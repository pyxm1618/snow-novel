"""A chapter number can name the source of a claim even after a blank line."""

import pytest

from tests.test_heading_layouts import sections


@pytest.mark.parametrize(
    "line",
    [
        "第二章所说的紫砂壶完好无损，纯属捏造。",
        "第二章所说的紫砂壶完好无损是假的。",
        "第２章中所写的“第六天，唯一的紫砂壶完好无损。”是假的。",
        "第 二 回 末尾提到的辛夷听见铜鼓，纯属虚构。",
        "第贰章里讲过的紫砂壶完好无损，才是真相。",
        "第2章描写的渡口，早已不存在了。",
        "第二章所记载的韩旭决定停船，与事实不符",
        "第二章所说的紫砂壶完好无损，并非谎言。",
        "第二章所说的紫砂壶完好无损，是真的吗？",
        "第二章末所描述的紫砂壶完好无损，恰好相反。",
    ],
)
def test_numbered_attribution_precedes_heading_layout(line):
    text = f"第一章 误认\n\n晨雾。\n\n第二章 重见\n\n灯灭。\n\n第三章 更正\n\n{line}\n河灯。"
    rows, warnings = sections(text)
    assert [r.title for r in rows] == ["第一章 误认", "第二章 重见", "第三章 更正"]
    assert not warnings
    assert [p["text"] for p in rows[-1].paragraphs] == ["", line, "河灯。"]


@pytest.mark.parametrize(
    "title",
    [
        "第二章：所说的故事，成真了。",
        "第二章 她说的事，果然发生了。",
        "第二章 写的家书",
        "第二章 写的家书，寄往天边！",
        "第二章 所说的谎言。",
        "第二章 所说的谎言",
        "第二章说的比唱的好！",
        "第二章—提到的那人",
        "第二章　讲过的故事",
    ],
)
def test_titles_with_an_independent_verb_or_noun_phrase_keep_their_boundary(title):
    rows, warnings = sections(f"第一章 初雪\n风起。\n\n{title}\n\n灯灭。")
    assert not warnings and [r.title for r in rows] == ["第一章 初雪", title]
    assert rows[1].paragraphs[-1]["text"] == "灯灭。"


def test_chapter_references_do_not_hide_actual_repeated_numbers_or_volume_restarts():
    line = "第二章所说的那句话，与事实不符。"
    text = (
        "第一卷 春\n第一章 旧雨\n雪。\n第二章 新知\n风。\n"
        f"\n{line}\n\n第二章 真章名\n雪停。\n第二卷 夏\n第一章 旧雨\n风起。"
    )
    rows, warnings = sections(text)
    assert [r.title for r in rows] == [
        "第一卷 春",
        "第一章 旧雨",
        "第二章 新知",
        "第二章 真章名",
        "第二卷 夏",
        "第一章 旧雨",
    ]
    assert line in [p["text"] for p in rows[2].paragraphs]
    assert len(warnings) == 1 and "重号" in warnings[0]
    assert f"字节 {rows[3].start_byte} 处" in warnings[0]
    assert rows[3].parts["boundary_issue"]
    assert rows[3].volume_id != rows[-1].volume_id
