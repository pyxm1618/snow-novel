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


@pytest.mark.parametrize(
    "opening, title",
    [
        ("第一章 暮霞", "第二章 说的就是你！"),
        ("第一章 暮霞", "第二章 说的全是谎话"),
        ("第一章 暮霞", "第二章 说的都是真话"),
        ("第一章 暮霞", "第二章 说的是你"),
        ("第一章 暮霞", "第二章：说的就是你！"),
        ("第一章 灯影", "第２章　讲过的原来是他？"),
        ("第一回 秋凉", "第贰回 写的竟全是她的名字"),
        ("第一章 小楼", "第二章 提到的不是我！"),
        ("第一章 星河", "第二章 描写的那座山是故乡"),
        ("第一章 星河", "第二章 写的那封信是给你的"),
        ("第一章 星河", "第二章 写的是假的印章"),
        ("第一章骤雨", "第二章说的就是你！"),
        ("第一章 小径", "第二章 中原的消息"),
        ("第一章 小径", "第二章 里应外合"),
        ("第一章 小径", "第二章 的确如此"),
        ("第一章小径", "第二章的确如此"),
        ("第一回 观潮", "第二回 讲的尽是假话"),
        ("第一章 小径", "第二章 提到的那个人"),
    ],
)
@pytest.mark.parametrize("gap", ["", "　\r\n"])
def test_independent_predicates_follow_the_numbered_title_series(opening, title, gap):
    prefix = f"{opening}\r\n涛声。\r\n{gap}"
    rows, warnings = sections(prefix + title + "\r\n" + gap + "谜底。")
    assert [r.title for r in rows] == [opening, title] and not warnings
    assert rows[1].start_byte == len(prefix.encode())
    assert "谜底" not in str(rows[0].paragraphs)


@pytest.mark.parametrize(
    "comment",
    [
        "第二章中的那封信，后来我才知道是伪造的。",
        "第二章里的说法，读者早就知道不是真的。",
        "第二章，那本书我翻了三遍才敢往下看。",
        "第贰回的船夫早就认出了他。",
        "第二章　里的每一处地名，都是作者编的。",
        "第二章中那道命令，直到天亮才传到。",
        "第二章里的那艘渡船并不存在。",
        "第二章所说的韩旭决定停船是假的。",
        "第二章 说的韩旭决定停船是假的。",
        "第二章 讲的“渡口仍然开放。”其实并不属实。",
        "第二章 写过的那件事，纯属杜撰。",
        "第二章提到的那桩生意，早就取消了。",
        "第二章记载的日期与事实不符。",
        "第二章所写的并非事实。",
        "第二章里关于夜袭的记载并不属实。",
        "第二章说的并非事实。",
        "第二章提到的那个人根本不在现场。",
        "第二章写得非常精彩。",
        "第二章 说的“船已返航。”纯属子虚乌有。",
    ],
)
def test_a_dependent_subject_or_verdict_stays_in_prose_even_at_the_next_number(comment):
    rows, warnings = sections(f"第一章 初见\n\n涛声。\n\n{comment}\n\n灯灭。")
    assert len(rows) == 1 and not warnings
    assert comment in [p["text"] for p in rows[0].paragraphs]


def test_a_repeated_number_alone_cannot_erase_an_independent_heading_or_split_a_correction():
    line = "第二章说的韩旭决定停船是假的。"
    repeat = "第二章 讲的正是你！"
    text = f"第一章 夜雨\n灯火。\n第二章 暮雪\n\n{line}\n\n{repeat}\n\n海潮。"
    rows, warnings = sections(text)
    assert [r.title for r in rows] == ["第一章 夜雨", "第二章 暮雪", repeat]
    assert line in [p["text"] for p in rows[1].paragraphs]
    assert len(warnings) == 1 and "重号" in warnings[0]


def test_uncertain_attribution_warns_at_the_first_unresolved_byte_without_using_later_titles():
    prefix = "第一章：回家\r\n夜色。\r\n"
    line = "第二章 讲的全是旧事"
    for later in ("", "\n第二章：次日\n雨声。"):
        rows, warnings = sections(prefix + line + "\n火光。" + later, encoding="gb18030")
        assert rows[0].parts["boundary_issue"] and line in str(rows[0].paragraphs)
        assert len(warnings) == 1 and f"字节 {len(prefix.encode('gb18030'))} 处" in warnings[0]
        assert "疑似章标题" in warnings[0]


def test_initial_heading_can_start_a_series_without_a_preceding_chapter():
    rows, warnings = sections("第一章 讲的都是往事\n灯火。\n第二章 写的尽是离别\n岸边。")
    assert [r.title for r in rows] == ["第一章 讲的都是往事", "第二章 写的尽是离别"]
    assert not warnings
