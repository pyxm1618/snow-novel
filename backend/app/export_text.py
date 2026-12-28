"""Render the current manuscript while preserving imported layout independently of history IDs."""

from collections import defaultdict

from fastapi import HTTPException

from .models import Staged


def sections(view: dict):
    chapters = defaultdict(list)
    for chapter in view["chapters"]:
        chapters[chapter["volume_id"]].append(chapter)
    yield from chapters.pop(None, [])
    for volume in view["volumes"]:
        yield volume
        yield from chapters.pop(volume["id"], [])
    if chapters:
        raise HTTPException(409, "目录包含未知卷，无法生成完整导出")


def render_section(entry: dict, row: Staged | None, raw: bytes, encoding: str):
    """Return a section and whether a separator must be supplied before the next one."""
    paragraphs = entry.get("paragraphs")
    if row is None:
        content = entry["title"]
        if paragraphs is not None:
            content += "\n" + "\n".join(p["text"] for p in paragraphs)
        return content, True

    prefix = raw[row.start_byte : row.parts["body_start"]].decode(encoding)
    if row.parts["kind"] == "body":
        # A preface has a directory label but no physical heading in the source.
        if entry["title"] != row.title:
            prefix += entry["title"] + "\n"
    elif entry["title"] != row.title:
        prefix = prefix.replace(row.title, entry["title"], 1)
    if paragraphs is None:
        return prefix, not prefix.endswith(("\n", "\r"))

    endings = row.parts["endings"]
    if not endings and len(paragraphs) == 1 and not paragraphs[0]["text"]:
        return prefix, not prefix.endswith(("\n", "\r"))
    if not endings and prefix and not prefix.endswith(("\n", "\r")):
        prefix += "\n"
    by_id = {p["id"]: e for p, e in zip(row.paragraphs, endings)}
    default = next((ending for ending in endings if ending), "\n")
    lines = [prefix]
    for i, p in enumerate(paragraphs):
        ending = by_id.get(p["id"], endings[i] if i < len(endings) else "")
        if i + 1 < len(paragraphs):
            ending = ending or default
        elif endings:
            ending = endings[-1]
        lines.extend((p["text"], ending))
    return "".join(lines), not lines[-1]


def render_text(view: dict, rows: list[Staged], raw: bytes, encoding: str):
    original = {str(row.chapter_id or row.volume_id): row for row in rows}
    preserve = bool(rows) and view["catalog_version"] == 1
    pieces = []
    needs_separator = False
    for entry in sections(view):
        row = original.pop(entry["id"], None)
        if preserve and row is None:
            raise HTTPException(409, "目录与导入清单不符")
        section, following = render_section(entry, row, raw, encoding)
        if not preserve:
            if row and row.start_byte == 0 and encoding == "utf-8":
                section = section.removeprefix("\ufeff")
            section = section.replace("\r\n", "\n").replace("\r", "\n")
        if needs_separator:
            pieces.append("\n")
        pieces.append(section)
        needs_separator = following
    if original:
        raise HTTPException(409, "目录缺少导入时的章节或卷")
    return "".join(pieces).encode()
