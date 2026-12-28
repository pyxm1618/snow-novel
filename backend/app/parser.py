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
PARSER_VERSION = 4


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


def heading(
    line: str,
    previous: int | None,
    after_break: bool,
    *,
    version: int = PARSER_VERSION,
    volume_start: bool = False,
    before_blank: bool = False,
) -> tuple[str, int, str, bool] | str | None:
    """Return a heading, a reason to flag an uncertain line, or None for prose."""
    title = line.strip()
    if len(title) > 160:
        return None
    match = HEADING.match(title)
    if not match:
        return None
    number, kind, suffix = match.groups()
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

    def section(end: int):
        if end - start > MAX_SECTION:
            raise InvalidText(f"字节 {start} 起的单节超过 4 MiB，请补充分章后重试")
        is_volume = kind == "卷"
        parts = {"body_start": body_start, "endings": endings, "kind": kind}
        if upload.parser_version >= 4 and boundary_issue:
            parts["boundary_issue"] = True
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
        found = heading(
            text,
            previous,
            after_break,
            version=upload.parser_version,
            volume_start=kind == "卷",
            before_blank=raw[end : end + 1] in (b"\r", b"\n"),
        )
        after_break = not text.strip()
        if isinstance(found, tuple):
            if kind != "body" or any(p["text"].strip() for p in paragraphs):
                yield section(byte)
                position += 1
                start = byte
            paragraphs, endings = [], []
            kind, number, title, mixed = found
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
