"""Strict TXT decoding with byte-complete chapter and volume provenance."""

import hashlib
import re
from collections.abc import Iterator
from uuid import uuid5

from .models import Staged, Upload

NUMERALS = "零〇一二三四五六七八九十百千万两壹贰叁肆伍陆柒捌玖拾佰仟"
HEADING = re.compile(rf"^第\s*([0-9０-９{NUMERALS}]+)\s*([章回卷])([^\r\n]*)$")
LINE = re.compile(rb"[^\r\n]*(?:\r\n|\r|\n|$)")
MAX_SECTION = 4 * 1024 * 1024
PARSER_VERSION = 14
TITLE_MARKS = ":：﹕·—–-－【（(．."
STOPS = "。．｡.？！?!"
CLAUSES = "，,；;、"
CLOSERS = "”’」』】）)"
REFERENCE = re.compile(
    r"^(?:[里中]的?|的)(?:人|内容|标题|故事|开头|结尾|那|这|写|讲|说|提|有|[，,])"
    r"|^(?:我|你|您|他|她|读者|作者|编辑|大家|请|怎么|为何|还没|已经).{0,15}"
    r"(?:读过|翻过|读完|看完|翻了|翻到|读了|读懂|再读|看过|写完|记得|重读|重写)"
    r"|^(?:等|留到|建议).{0,15}(?:再读|重读|再看)"
    rf"|^(?:翻|看|读|写)(?:完了|过了|了[几0-9０-９{NUMERALS}]+[遍次回]|到第)"
)
CHAPTER_ATTRIBUTION = re.compile(
    r"(?:中|里|末尾?)?(?:所)?(?:说|写|讲|提|记载|描述|描写)(?:过|到)?的"
)
MENTION = re.compile(rf"第\s*([0-9０-９{NUMERALS}]{{1,32}})\s*[章回卷]")
ENUMERATION = re.compile(
    rf"(?P<link>[、,，和与及或至到]|以及)\s*(?P<ordinal>第\s*)?"
    rf"[0-9０-９{NUMERALS}]+\s*(?P<unit>[章回卷])"
)
# A collective adverb can follow a final unnumbered object or a reader.
COLLECTIVE = re.compile(
    r"(?:(?:和|与|及|以及)[^，,。！？]+?)?"
    r"(?:我|你|他|她|作者|读者|编辑|大家)?(?:都|均|皆|各自|分别|一并|一起|全都|同时)"
    r"(?P<predicate>.+)"
)
LIST_PREDICATE = re.compile(
    r"(?:我|你|他|她|作者|读者|编辑|大家)?"
    r"(?:[被是已要有没很太未]|需要|可以|尚未|还没|还是|不再|[里中]的?"
    r"|[读看翻写改删][过了完得到]|[讲说写]的是|重[读写印])"
)
READ_TIMES = rf"好?[几0-9０-９{NUMERALS}]+[遍次回]"
READ_COUNT = re.compile(rf"^(?:了|过)?{READ_TIMES}")
# In a comment the chapter itself can be the object, with a count or page
# position instead of a separate object. The subject need not be a pronoun.
READING_COMMENT = re.compile(rf"[读看翻写](?:[完过]?了?{READ_TIMES}|到.{{0,4}}页$)")
OBJECTLESS_READING = re.compile(r"[读看翻写](?:[完过]了?|了)$")


# v9 checks the complete first clause. A count or page inside a longer
# noun phrase (e.g. 读了三遍的信) is not evidence against a heading.
READING_EXTENT = (
    rf"[读看翻写](?:[完过]?了?{READ_TIMES}|到(?:第?[0-9０-９{NUMERALS}]+|首|末|尾|最后一)页)"
)
READING_CLAUSE = re.compile(
    rf"(?P<subject>[^的把将]{{0,3}}?(?:已经|曾经|刚刚|又|已)?)"
    rf"{READING_EXTENT}(?:了|(?:才|还|都|仍|也)[^的]*[读看懂白])?"
)


class InvalidText(ValueError):
    pass


def ordinal(text: str):
    if text.isdecimal():
        return int(text)
    digits = {
        c: i for row in ("零一二三四五六七八九", "〇壹贰叁肆伍陆柒捌玖") for i, c in enumerate(row)
    }
    digits["两"] = 2
    units = {"十": 10, "拾": 10, "百": 100, "佰": 100, "千": 1000, "仟": 1000, "万": 10000}
    value = part = 0
    for char in text:
        if char.isdecimal():
            part = part * 10 + int(char)
        elif char in digits:
            part = part * 10 + digits[char]
        elif char == "万":
            value = (value + part or 1) * 10000
            part = 0
        else:
            value += (part or 1) * units[char]
            part = 0
    return value + part


def title_style(suffix: str, marks: str):
    tail = suffix.lstrip()
    if tail and tail[0] in marks:
        return "explicit"
    if suffix and suffix[0].isspace():
        return "spaced"
    return "compact"


def v8_reading_comment(first, compound):
    """Reproduce the original prefix checks only for interrupted v8 uploads."""
    if READING_COMMENT.search(first):
        return True
    if not compound:
        return False
    mention = REFERENCE.match(first)
    return OBJECTLESS_READING.search(first) or (
        mention
        and (
            first.startswith(("里", "中", "的"))
            or first[mention.end() :].strip() in {"", "了", "过"}
        )
    )


def v9_chapter_comment(stem, punctuated, style, strong_layout):
    """Only a complete reading clause can disqualify a numbered title."""
    first, *rest = re.split(f"[{CLAUSES}{STOPS}]", stem, maxsplit=1)
    first = first.strip()
    extent = READING_CLAUSE.fullmatch(first)
    if extent:
        # An isolated count without a subject can itself introduce a title.
        if not extent["subject"] and strong_layout:
            return None
        if rest or (punctuated and extent["subject"] and style != "explicit"):
            return False
        if not strong_layout:
            return "读次或页码可能在谈论本章，无法确认题名"
        return None

    # 章里 / 章中 / 章的 link the number directly to the following prose.
    linked = first.startswith(("里", "中", "的")) and REFERENCE.match(first)
    if linked and style == "compact":
        return False
    if REFERENCE.fullmatch(first) or REFERENCE.fullmatch(first.removesuffix("了")):
        if rest or (punctuated and style == "compact"):
            return False
        if punctuated and style != "explicit":
            return "可能是在谈论该章节，无法确认题名"
    return None


# A reading count, page or objectless verb is not a decision. The *entire*
# continuation must still refer to reading the same chapter, without naming
# a new object or adding a separate event.
READER = rf"[^的把将{CLAUSES}{STOPS}]{{0,3}}?(?:已经|曾经|刚刚|又|已)?"
READING_ACTION = re.compile(
    rf"(?P<subject>{READER})(?:(?P<extent>{READING_EXTENT})了?|[读看翻写](?:[完过懂]了?|了))"
)
READING_RESULT = (
    r"(?P<modifier>(?:却|可是|可)?(?:才|终于|还[是]?|仍[然旧]?|都|也|始终)?(?:没[有能]?|未|不|无法)?)"
    r"(?P<predicate>[读看翻写]?(?:懂|完|明白)|记得|理解|解|敢?(?:往下|接着|继续)[读看翻写])了?"
)
READING_SENTENCE = re.compile(rf"{READER}{READING_EXTENT}{READING_RESULT}")
READING_OUTCOME = re.compile(rf"{READING_ACTION.pattern}\s*[{CLAUSES}]?\s*{READING_RESULT}")


def ambiguous_outcome(stem: str) -> bool:
    """A bare result can describe an event in the story or a reader's reaction."""
    phrase = READING_OUTCOME.fullmatch(stem)
    if not phrase:
        return False
    # A named reader plus an assessment or a reference to continuing or
    # finishing the chapter can identify commentary. Otherwise use layout.
    return not phrase["subject"] or (
        phrase["modifier"] in {"", "才", "终于"}
        and not phrase["predicate"].endswith(tuple("读看翻写完"))
    )


def comments_on_chapter(stem: str, style: str, punctuated: bool) -> bool:
    first, *other = re.split(f"[{CLAUSES}{STOPS}]", stem, maxsplit=1)
    first = first.strip()
    action = READING_ACTION.fullmatch(first)
    linked = first.startswith(("里", "中", "的")) and REFERENCE.match(first)
    if other:
        reply = other[0].strip()
        if (action or linked or REFERENCE.fullmatch(first)) and re.fullmatch(
            rf"(?:谁?{READING_RESULT}|(?:不用|不必|过几日)再[讲读看翻])", reply
        ):
            return True
        if action and first.endswith("页"):
            return bool(re.fullmatch(r"(?:发现)?只剩下?(?:白纸|空白)", reply))
        # Only the established finish-reading constructions. A generic short
        # action after 才敢/才去 can be an independent event in a title.
        return bool(
            action
            and not action["extent"]
            and style != "explicit"
            and punctuated
            and re.fullmatch(r"才(?:敢[进出]门|去[借找还]书)", reply)
        )
    if READING_SENTENCE.fullmatch(stem):
        return True
    if style == "explicit" or not punctuated:
        return False
    return bool(
        (action and action["subject"] and action["extent"])
        or (style == "compact" and (linked or REFERENCE.fullmatch(stem.removesuffix("了"))))
        or re.fullmatch(r"([读看翻写])\1+", stem)
    )


def numbered_continuation(tail, kind, layout):
    """Resolve a possible list before treating 、 as a title separator."""
    item = ENUMERATION.match(tail)
    if not item:
        return None
    rest = tail[item.end() :].strip()
    multiple = False
    while following := ENUMERATION.match(rest):
        multiple = True
        rest = rest[following.end() :].strip()
    phrase = rest.rstrip(CLOSERS + STOPS).strip()
    listed = multiple or bool(item["ordinal"]) or item["unit"] == kind
    if not phrase and listed:
        return False
    comment = phrase.lstrip(CLAUSES).strip()
    if comments_on_chapter(comment, "compact", rest != phrase):
        return False
    collective = COLLECTIVE.fullmatch(comment)
    if collective and (
        listed or LIST_PREDICATE.match(collective["predicate"]) or comment.endswith(("了", "吗"))
    ):
        return False
    # Predicate markers following a bare measure can also introduce a noun
    # modifier ("被遗忘的…"). Do not mistake that for a comment on a list.
    if (
        listed
        and LIST_PREDICATE.match(comment)
        and (multiple or item["ordinal"] or not re.search("的.+", comment))
    ):
        return False
    # A single unit with an attached continuation may be a measure or the
    # first character of a compound. Check the whole title as usual.
    if not multiple and item["link"] == "、" and layout and phrase and phrase[0] not in CLAUSES:
        return None
    return "后续编号可能是章节列举，无法确认题名"


def v13_attributed_prose(tail, style):
    """A chapter can be the source of a claim, including a quoted or disputed one."""
    if style == "explicit":
        return False
    phrase = re.sub(r"[\s\u200b\u200c\u200d\u2060\ufeff]", "", tail)
    if not (link := CHAPTER_ATTRIBUTION.match(phrase)):
        return False
    claim = phrase[link.end() :]
    # Preserve standalone title phrases such as “写的家书” and “说的比唱的好”.
    # Location or 所 links the clause to the chapter. A bare verb needs
    # evidence of the following assertion, not just an attached object.
    linked = phrase.startswith(("中", "里", "末", "所"))
    if not any(c.isalnum() for c in claim):
        return False
    if linked and style == "compact":
        return True
    if (linked or style == "compact") and re.search(r"[，,；;。！？!?].+", claim):
        return True
    return bool(re.search(r".(?:是|并非|纯属|实属|与事实|与真相|有误|不实|失实)", claim))


# A possessive particle or locative links the following subject to the chapter.
# Do not mistake the initial character of a word such as 中原 for a locative.
CHAPTER_SUBJECT = re.compile(r"(?:[里中](?:的|关于|有关|所述|(?=[这那]))|的(?=[这那]))(?=.)")
CHAPTER_EVALUATION = re.compile(
    r"(?:写|讲|描写|描述|叙述|安排)得(?:很|太|真|非常|十分|不|有些|比较|相当).+"
)
# An adverb can intervene between the nominalised verb and its copula. This
# is different from a verdict about a *separate* attributed proposition.
DIRECT_PREDICATE = re.compile(
    r"(?:原来|竟然|其实|根本|偏偏|完全|到底|究竟|一直|始终|[就正才都全尽皆均俱却只竟也还并不真可又更偏]){0,5}"
    r"(?:是|非|乃|系|为).+"
)
VERDICT = re.compile(
    r"(?:(?:是|非|属|为|系)(?:一[派场句种则])?(?:真[的话相]?|假[的话]?|事实|谎[言话]|虚构|捏造|杜撰|错误?的?)"
    r"|(?:与|跟|同|和)(?:事实|实际|实情|真相|现实).+|(?:不|未)属实|有误|不实|失实|不成立"
    r"|(?:纯属|实属).+|被(?:推翻|否认|更正|证实|撤回))"
    r"(?:了|吗|呢|吧)?$"
)


def attribution_boundary(tail, style, series, isolated):
    """Distinguish a chapter-dependent claim from a self-contained title."""
    if style == "explicit":
        return None
    phrase = re.sub(r"[\s\u200b\u200c\u200d\u2060\ufeff]", "", tail).rstrip(STOPS)
    if CHAPTER_SUBJECT.match(phrase) or (
        style == "compact"
        and (re.match(r"的(?!确).", phrase) or CHAPTER_EVALUATION.fullmatch(phrase))
    ):
        return False
    link = CHAPTER_ATTRIBUTION.match(phrase)
    if not link:
        return None
    claim = phrase[link.end() :]
    if not any(c.isalnum() for c in claim):
        return "归属句不完整，无法确认题名"
    linked = phrase.startswith(("中", "里", "末", "所"))
    compound = re.search(r"[，,；;。！？!?].+", claim)
    if linked and (style == "compact" or compound):
        return False
    verdict = VERDICT.search(claim)
    if DIRECT_PREDICATE.match(claim):
        if not linked and (series or (isolated and style == "spaced")):
            return None
        if linked or (style == "compact" and verdict):
            return False
        return "可能在评论该章节，缺少连续同格式章号或独立题名版式"
    if verdict or (style == "compact" and compound):
        return False
    # A demonstrative can begin a whole noun phrase in a title. Look for a
    # following assertion before treating it as a comment on the named chapter.
    if (linked or style == "compact") and re.match(
        r"(?:[这那其]|[^的]+的).+?(?:早已|早就|已经|根本|仍然|从未|并不|并未|已被|[却又才都]被).+",
        claim,
    ):
        return False
    return None


def title_boundary(
    suffix, kind, index, previous_title, preceding_line, section_start, before_blank, version
):
    """Treat a reading verb with its own object like any other title."""
    marks = TITLE_MARKS + "、" if version >= 10 else TITLE_MARKS
    style = title_style(suffix, marks)
    tail = suffix.lstrip()
    if not tail:
        return True
    if version == 13 and kind in "章回" and v13_attributed_prose(tail, style):
        return False
    if version == 11 and ENUMERATION.match(tail):
        # Preserve the prefix-only decision for interrupted v11 uploads.
        return False
    prior = HEADING.match(previous_title)
    consecutive = prior is not None and ordinal(prior[1]) + 1 == index
    parallel = consecutive and title_style(prior[3], marks) == style
    if version >= 14 and kind in "章回":
        decision = attribution_boundary(
            tail,
            style,
            parallel and prior[2] == kind,
            section_start and (before_blank or (not prior and index == 1)),
        )
        if decision is not None:
            return decision
    if version >= 12:
        matching = parallel and prior[2] == kind and prior[3].lstrip().startswith("、")
        decision = numbered_continuation(tail, kind, section_start or before_blank or matching)
        if decision is not None:
            return decision
    if style != "explicit" and tail[0] in CLAUSES + "。｡？！?!":
        if version >= 10 and not tail.rstrip(CLOSERS).endswith(tuple(STOPS)):
            return "章号后直接接分句标点，无法确认题名"
        return False
    text = tail.lstrip(marks).strip().rstrip(CLOSERS)
    stem = text.rstrip(STOPS)
    punctuated = text != stem
    if version >= 8:
        first, *rest = re.split(f"[{CLAUSES}]", stem, maxsplit=1)
        first = first.strip()
        strong_layout = style == "explicit" or section_start or before_blank or parallel
        if version == 8:
            if v8_reading_comment(first, bool(rest)):
                return False
        elif version == 9:
            decision = v9_chapter_comment(stem, punctuated, style, strong_layout)
            if decision is not None:
                return decision
        else:
            if version >= 11 and ambiguous_outcome(stem):
                return True if strong_layout else "缺少明确的题名分隔、空行或连续同格式章号"
            if comments_on_chapter(stem, style, punctuated):
                return False
            if not any(c.isalnum() for c in stem):
                return "缺少可识别的题名"
            if any(c in stem for c in STOPS):
                return "题名含分句标点，可能是叙述句"
            if not strong_layout and READING_ACTION.fullmatch(first):
                return "可能是在谈论该章节，无法确认题名"
            if len(stem) > 32 and not rest:
                return True if strong_layout else "题名过长且缺少分隔或连续的同格式章号"
        if rest:
            if (
                (version < 10 and len(stem) > 32)
                or any(c in stem for c in STOPS)
                or not any(c.isalnum() for c in rest[0])
                or (punctuated and len(first) < 3)
            ):
                return "题名含分句标点，可能是叙述句"
            # Strong layout or a matching series works even if the previous title
            # ends differently. Never silently absorb an unmatched candidate.
            if strong_layout:
                return True
            return "分句缺少空行或连续的同格式章号，无法确认题名"

    reference = REFERENCE.match(tail) if version < 9 else None
    if reference:
        # Version 5 rejected even a partial match. Keep old staged rows intact.
        if version == 5:
            return False
        remainder = stem[reference.end() :].strip()
        if tail.startswith(("里", "中", "的")) or READ_COUNT.match(remainder):
            return False
        # A comma between two actions is part of an otherwise ordinary title
        # when the first action has its own object. A comma immediately after
        # the chapter number was already classified as running prose above.
        if any(c in stem for c in STOPS) or (version == 6 and any(c in stem for c in CLAUSES)):
            return False
        if any(c in stem for c in CLAUSES):
            first_object = re.split(f"[{CLAUSES}]", remainder, maxsplit=1)[0].strip()
            if punctuated or first_object in {"", "了", "过"}:
                return False
            if style == "compact" or len(stem) > 32:
                return "分句较长或缺少分隔，无法确认题名"
        if not remainder and punctuated:
            if style == "compact":
                return False
            return "可能是在谈论该章节，无法确认题名"
    if not punctuated and not any(c in tail for c in "。．｡"):
        return style != "compact" or (len(tail) <= 32 and not any(c in CLAUSES for c in tail))
    if not any(c.isalnum() for c in stem):
        return "缺少可识别的题名"
    if len(stem) > 32:
        return "题名过长" if style == "explicit" else False
    if any(c in stem for c in CLAUSES + STOPS):
        return "题名含分句标点，可能是叙述句"
    if style == "explicit":
        return True

    same_layout = parallel and (version >= 9 or prior[3].rstrip(CLOSERS).endswith(tuple(STOPS)))
    if style == "compact":
        if same_layout or (section_start and (consecutive or (not prior and index == 1))):
            return True
        return "章号与题名之间缺少分隔"
    if section_start or before_blank or (consecutive and text.endswith(("？", "！", "?", "!"))):
        return True
    if same_layout and not any(ordinal(m[1]) == index for m in MENTION.finditer(preceding_line)):
        return True
    return "前后没有空行，未能确认与前一标题同一格式"


def heading(
    line: str,
    previous: int | None,
    after_break: bool,
    *,
    version: int = PARSER_VERSION,
    volume_start: bool = False,
    before_blank: bool = False,
    previous_title: str = "",
    preceding_line: str = "",
) -> tuple[str, int, str, bool] | str | None:
    """Return a heading, a reason to flag an uncertain line, or None for prose."""
    title = line.strip()
    if version < 10 and len(title) > 160:
        return None
    match = HEADING.match(title)
    if not match:
        return None
    if len(title) > 256:
        return "超过可编辑的 256 字标题上限"
    number, kind, suffix = match.groups()
    if version >= 5:
        index = ordinal(number)
        boundary = title_boundary(
            suffix,
            kind,
            index,
            previous_title,
            preceding_line,
            after_break or volume_start,
            before_blank,
            version,
        )
        if boundary is not True:
            return boundary or None
        mixed = not number.isdecimal() and any(c.isdecimal() for c in number)
        return kind, index, title, mixed

    # Versions 2–4 must reproduce the exact ranges and flags of interrupted imports.
    tail = suffix.lstrip()
    # A numbered clause within a sentence is not a boundary.
    if tail and tail[0] in "，,。；;、":
        return None
    explicit = bool(tail) and tail[0] in ":：·—-【（("
    separated = explicit or bool(suffix) and suffix[0].isspace()
    index = ordinal(number)
    if "。" in tail:
        stem = tail.rstrip("”’」』】）)").removesuffix("。")
        if not any(c.isalnum() for c in stem):
            return None
        if len(stem) > 32 or any(c in stem for c in "，,。；;、？！?!"):
            if explicit:
                return "题名过长或含分句标点"
            return None
        if not separated:
            if after_break and not before_blank:
                return "章号与题名之间缺少分隔"
            return None
        if not (after_break or volume_start or explicit):
            if not before_blank:
                return "前面没有空行，章号后只有空白分隔"
            return None
        # Preserve byte ranges already staged by earlier parsers. Version 3
        # accepted only consecutive, separated headings after a blank line.
        if version < 4 and not (
            version == 3
            and kind != "卷"
            and after_break
            and previous is not None
            and index == previous + 1
            and tail.endswith("。")
        ):
            return "旧版导入已固定原分段"
    elif not separated and (len(suffix) > 32 or any(c in suffix for c in "，,；;、")):
        return None
    # A compact exclamatory title is plausible at a section break with a
    # consecutive number. Otherwise keep ambiguous running prose as text.
    if tail.rstrip("”’」』）)").endswith(("？", "！", "?", "!")):
        consecutive = previous is None or previous + 1 == index
        if not separated and not after_break:
            return None
        if not consecutive and not (after_break and separated) and not (version >= 4 and explicit):
            return None
    mixed = not number.isdecimal() and any(c.isdecimal() for c in number)
    return kind, index, title, mixed


def paragraph(upload: Upload, byte: int, text: str):
    return {
        "id": str(uuid5(upload.id, f"paragraph:{byte}")),
        "text": text,
        "marks": [],
        "indent": 0,
    }


def parse(raw: bytes, upload: Upload, warnings: list[str]) -> Iterator[Staged]:
    """Emit nonoverlapping sections; each byte belongs to a prefix, title or paragraph."""
    position = start = 0
    volume_id = previous = None
    paragraphs = []
    endings = []
    title = "未分章正文"
    kind = "body"
    prefix = 3 if raw.startswith(b"\xef\xbb\xbf") and upload.encoding == "utf-8" else 0
    body_start = prefix
    after_break = True
    boundary_issue = False
    uncertain_headings = {}

    def section(end: int):
        if end - start > MAX_SECTION:
            raise InvalidText(f"字节 {start} 起的单节超过 4 MiB，请补充分章后重试")
        is_volume = kind == "卷"
        parts = {"body_start": body_start, "endings": endings, "kind": kind}
        if upload.parser_version >= 4 and boundary_issue:
            parts["boundary_issue"] = True
        if uncertain_headings:
            parts["uncertain_headings"] = uncertain_headings
        return Staged(
            owner_id=upload.owner_id,
            book_id=upload.book_id,
            upload_id=upload.id,
            position=position,
            parser_version=upload.parser_version,
            start_byte=start,
            end_byte=end,
            digest=hashlib.sha256(raw[start:end]).hexdigest(),
            parts=parts,
            title=title,
            volume_id=volume_id,
            chapter_id=None if is_volume else uuid5(upload.id, f"chapter:{start}"),
            paragraphs=[] if is_volume else paragraphs or [paragraph(upload, body_start, "")],
        )

    for match in LINE.finditer(raw, prefix):
        byte, end = match.span()
        if byte == end:
            continue
        line = match.group()
        content = line.rstrip(b"\r\n")
        try:
            text = content.decode(upload.encoding, errors="strict")
        except UnicodeDecodeError as exc:
            raise InvalidText(f"字节 {byte + exc.start} 处无法按 {upload.encoding} 解码") from None
        if "\x00" in text or "\ufffd" in text:
            raise InvalidText(f"字节 {byte} 处存在空字符或替换符，请核对原件")
        if len(text) > 1_000_000:
            raise InvalidText(f"字节 {byte} 起单段过长，请分段后重试")
        before_blank = raw[end : end + 1] in (b"\r", b"\n")
        if (
            upload.parser_version >= 5
            and not before_blank
            and end < len(raw)
            and text.lstrip().startswith("第")
        ):
            # A line of ordinary or ideographic spaces is a layout break too.
            following = LINE.match(raw, end).group()
            try:
                before_blank = not following.decode(upload.encoding).strip()
            except UnicodeDecodeError as exc:
                raise InvalidText(
                    f"字节 {end + exc.start} 处无法按 {upload.encoding} 解码"
                ) from None
        found = heading(
            text,
            previous,
            after_break,
            version=upload.parser_version,
            volume_start=kind == "卷",
            before_blank=before_blank,
            previous_title=title if previous is not None else "",
            preceding_line=paragraphs[-1]["text"] if paragraphs else "",
        )
        after_break = not text.strip()
        if isinstance(found, tuple):
            if kind != "body" or any(p["text"].strip() for p in paragraphs):
                yield section(byte)
                position += 1
                start = byte
            paragraphs, endings = [], []
            kind, number, title, mixed = found
            uncertain_headings = {}
            boundary_issue = mixed
            if mixed:
                warnings.append(f"字节 {byte} 处编号混用数字，按第 {number} {kind} 识别，请核对")
            body_start = end
            if kind == "卷":
                volume_id = uuid5(upload.id, f"volume:{byte}")
                previous = None
            else:
                if previous is not None and previous + 1 != number:
                    boundary_issue = True
                    if number > previous:
                        warnings.append(f"字节 {byte} 处第 {previous} 至 {number} 之间可能缺章")
                    else:
                        warnings.append(f"字节 {byte} 处第 {number} 章重号或倒序，已保留原顺序")
                previous = number
            continue
        if kind == "卷":
            if not text.strip():
                body_start = end
                continue
            yield section(byte)
            position += 1
            paragraphs, endings = [], []
            start = body_start = byte
            title, kind = "卷首正文", "body"
            boundary_issue = False
        if isinstance(found, str):
            warnings.append(f"字节 {byte} 处疑似章标题，{found}，保留为正文，请核对")
            boundary_issue = True
        paragraphs.append(paragraph(upload, byte, text))
        if upload.parser_version >= 14 and isinstance(found, str):
            # Identify the uncertain line independently of byte or paragraph
            # position. An edit can move it, remove it or replace its text.
            uncertain_headings[paragraphs[-1]["id"]] = hashlib.sha256(text.encode()).hexdigest()
        endings.append(line[len(content) :].decode("ascii"))
        if len(paragraphs) > 100_000 or end - start > MAX_SECTION:
            raise InvalidText(f"字节 {start} 起的单节过长，请补充分章后重试")
    if kind == "body" and not position:
        warnings.append("未识别到章标题，原文按一章保留")
    yield section(len(raw))


def verify_section(raw: bytes, row: Staged, encoding: str):
    start, end = row.start_byte, row.end_byte
    body = row.parts["body_start"]
    if not start <= body <= end or hashlib.sha256(raw[start:end]).hexdigest() != row.digest:
        raise InvalidText(f"字节 {start} 起的原件范围或指纹不符")
    endings = row.parts["endings"]
    if endings and len(endings) != len(row.paragraphs):
        raise InvalidText(f"字节 {start} 起的段数不符")
    decoded = "".join(p["text"] + ending for p, ending in zip(row.paragraphs, endings))
    if raw[body:end].decode(encoding) != decoded:
        raise InvalidText(f"字节 {body} 起的段落重组不符")
