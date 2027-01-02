"""Build bounded, ordered inputs from immutable editions before asking any model."""

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from uuid import UUID

from pydantic import Field

from app.parser import HEADING, ordinal

from .anchors import merge_intervals
from .contracts import Contract, Evidence, Index, ReviewRequest
from .policy import ModelBlocked, ModelFailure, digest, packed

# Bounded text around a literal source, never another paragraph.
CITATION_CONTEXT_RADIUS = 100


class ScopeError(ValueError):
    """No such range in the frozen manuscript."""


class Locator(Contract):
    ref: str = Field(pattern=r"^p[1-9][0-9]*$")
    quote: str = Field(min_length=1, max_length=1200)
    start: Index | None = None


@dataclass(frozen=True, slots=True)
class Span:
    ref: str
    chapter_id: str | None
    version: int
    paragraph_id: str
    volume: str | None
    index: int
    start: int
    text: str
    separator: str = ""
    # Private coordinates survive trimming. They are never part of visible().
    chapter_order: int | None = None
    chapter_number: tuple[str, int] | None = None

    @property
    def end(self):
        return self.start + len(self.text)

    def visible(self):
        # Never include UUIDs, titles, catalog length, suffix hashes, or plan metadata.
        return {"ref": self.ref, "start": self.start, "sep": self.separator, "text": self.text}

    def anchor(self):
        return {
            "chapter_id": self.chapter_id,
            "version": self.version,
            "paragraph_id": self.paragraph_id,
            "start": self.start,
            "end": self.end,
            "hash": digest([self.separator, self.text]),
            "ref": self.ref,
        }

    def trim(self, left: int, right: int):
        if not self.start <= left <= right <= self.end:
            raise ScopeError("段内码点超出该版原文")
        return replace(
            self,
            start=left,
            text=self.text[left - self.start : right - self.start],
            separator=self.separator if left == self.start else "",
        )


def source_literals(terms: Iterable[str], visible: Iterable[Span]) -> list[Span]:
    """One deterministic literal witness per search term, cut out of actual input.

    Unmatched or truncated search terms are never returned as strings.
    """
    rows = sorted(visible, key=lambda row: (row.index, row.start, row.end))
    hits = []
    for term in sorted(set(terms) - {""}):
        for row in rows:
            offset = row.text.find(term)
            if offset >= 0:
                start = row.start + offset
                hits.append(row.trim(start, start + len(term)))
                break
    return hits


def select_chapters(req: ReviewRequest, catalog: dict) -> tuple[list[str], list[str]]:
    entries = catalog["chapters"]
    ids = [c["id"] for c in entries]
    if req.scope == "outline":
        if not catalog["profile"].get("outline", "").strip():
            raise ScopeError("尚未保存大纲")
        return [], []
    if not entries:
        raise ScopeError("此书还没有可审阅的正文")
    if req.scope in {"chapter", "selection", "range"}:
        first, last = str(req.chapter_id), str(req.end_chapter_id or req.chapter_id)
        if req.scope != "range" and first != last:
            raise ScopeError("仅区间可指定不同的末章")
        if first not in ids or last not in ids:
            raise ScopeError("指定章节不在本书目录中")
        if entries[ids.index(first)]["version"] != req.version:
            raise ScopeError("章节版本已更新，请重新确认")
        target = ids[ids.index(first) : ids.index(last) + 1]
    elif req.scope == "volume":
        target = [c["id"] for c in entries if c["volume_id"] == str(req.volume_id)]
    else:
        target = ids
    if not target:
        raise ScopeError("范围为空或起止顺序颠倒")
    if req.context == "target":
        return target, target
    if req.context == "prefix":
        return target, ids[: ids.index(target[-1]) + 1]
    return target, ids


def selection_bounds(req: ReviewRequest, paragraphs: list[dict]):
    ids = [p["id"] for p in paragraphs]

    def point(pos, default):
        if not pos:
            return default
        if str(pos.paragraph_id) not in ids:
            raise ScopeError("选区锚点不在指定版本，请重新选择")
        i = ids.index(str(pos.paragraph_id))
        if pos.offset > len(paragraphs[i]["text"]):
            raise ScopeError("选区码点已超出段落")
        return i, pos.offset

    if not ids or len(set(ids)) != len(ids):
        raise ScopeError("段落清单为空或段号重复")
    begin = point(req.start, (0, 0))
    end = point(req.end, (len(ids) - 1, len(paragraphs[-1]["text"])))
    if begin >= end:
        raise ScopeError("请指定非空、顺序正确的文字")
    return begin, end


def citation(loc: Locator, visible: Iterable[Span]) -> Evidence:
    """Match in the actual input, never by searching elsewhere in the book."""
    if not loc.quote.strip():
        raise ScopeError("引文为空")
    found = {}
    for row in merge_intervals(s for s in visible if s.ref == loc.ref):
        if loc.start is not None:
            offset = loc.start - row.start
        else:
            offset = row.text.find(loc.quote)
        if offset < 0 or not row.text.startswith(loc.quote, offset):
            continue
        if loc.start is None and row.text.find(loc.quote, offset + 1) >= 0:
            raise ScopeError("引文不唯一，须补段内起点")
        start = row.start + offset
        found[start] = Evidence(
            chapter_id=row.chapter_id,
            version=row.version,
            paragraph_id=row.paragraph_id,
            start=start,
            end=start + len(loc.quote),
            quote=row.text[offset : offset + len(loc.quote)],
            context=row.text[
                max(0, offset - CITATION_CONTEXT_RADIUS) : offset
                + len(loc.quote)
                + CITATION_CONTEXT_RADIUS
            ],
        )
    if len(found) != 1 or not loc.quote.strip():
        raise ScopeError("引文不在本次可见原文中或不唯一")
    return next(iter(found.values()))


@dataclass(slots=True)
class Scope:
    target: list[Span]
    context: list[Span]
    lead: list[Span]
    gaps: list[str]
    by_ref: dict[str, Span]
    aliases: dict[str, set[str]]
    anchors: dict[str, set[str]]

    starts: list[int] = field(default_factory=list, init=False)
    positions: dict[str, int] = field(default_factory=dict, init=False)
    corpus: str = field(default="", init=False)
    volume_numbers: dict[str | None, int] = field(default_factory=dict, init=False)
    hits: dict[str, list[int]] = field(default_factory=dict, init=False)
    indexed_scenes: set[str] = field(default_factory=set, init=False)
    missing_prefix: list[str] = field(default_factory=list, init=False)
    missing_target: list[str] = field(default_factory=list, init=False)

    def __post_init__(self):
        # Only the authorized, already clipped context is searchable. A NUL sentinel
        # cannot occur in a manuscript and prevents matches across paragraph breaks.
        self.corpus = "\0".join(row.text for row in self.context)
        current = 0
        for index, row in enumerate(self.context):
            self.positions[row.ref] = index
            self.volume_numbers.setdefault(row.volume, len(self.volume_numbers) + 1)
            self.starts.append(current)
            current += len(row.text) + 1

    def literal(self, term):
        if not term or "\0" in term:
            return []
        if term in self.hits:
            return self.hits[term]
        matches = []
        cursor = 0
        while (offset := self.corpus.find(term, cursor)) >= 0:
            row = bisect_right(self.starts, offset) - 1
            matches.append(row)
            cursor = self.starts[row] + len(self.context[row].text) + 1
        if len(self.hits) < 1024 and len(matches) <= 1024:
            self.hits[term] = matches
        return matches

    def locate(self, item: Evidence) -> Evidence:
        matching = [
            r
            for r in self.context
            if r.chapter_id == (str(item.chapter_id) if item.chapter_id else None)
            and r.version == item.version
            and r.paragraph_id == item.paragraph_id
        ]
        if len(matching) != 1:
            raise ScopeError("反证不在本次允许的稿版内")
        return citation(Locator(ref=matching[0].ref, start=item.start, quote=item.quote), matching)

    def before(self, loc: Locator):
        if loc.ref not in self.by_ref:
            raise ScopeError("截点不存在")
        row = self.by_ref[loc.ref]
        hit = citation(loc, [row])
        return [s for s in self.context if s.index < row.index] + [
            row.trim(row.start, hit.start)
        ], row.trim(hit.start, hit.end)


def assemble(req: ReviewRequest, catalog: dict, editions: list[dict], memory: dict) -> Scope:
    target_ids, allowed = select_chapters(req, catalog)
    if req.scope == "outline":
        editions = [
            {
                "id": None,
                "version": catalog["profile_version"],
                "volume_id": None,
                "paragraphs": [{"id": "outline", "text": catalog["profile"]["outline"]}],
            }
        ]
        target_ids = [None]
    elif [e["id"] for e in editions] != allowed:
        raise ScopeError("实际可见章节与冻结清单不符")
    versions = {c["id"]: c["version"] for c in catalog["chapters"]}
    rows = []
    target = []
    lead = []
    indexes = {}
    target_ids = set(target_ids)
    gaps = list(catalog.get("import_gaps", []))
    missing_prefix = []
    missing_target = []
    entered_target = False
    order_by_id = {c["id"]: i for i, c in enumerate(catalog["chapters"])}
    for edition in editions:
        chapter = edition["id"]
        heading = HEADING.match(edition.get("title", "").strip())
        number = (heading[2], ordinal(heading[1])) if heading else None
        if chapter in target_ids:
            entered_target = True
        if chapter and versions[chapter] != edition["version"]:
            raise ScopeError("正文与冻结版本不一致")
        paragraphs = edition["paragraphs"]
        if not paragraphs or not any(p["text"].strip() for p in paragraphs):
            if chapter in target_ids:
                missing_target.append(f"{chapter} · 第 {edition['version']} 版为空")
                label = "目标章节"
            elif not entered_target:
                missing_prefix.append(f"{chapter} · 第 {edition['version']} 版为空")
                label = "前文章节"
            else:
                label = "查证章节"
            gaps.append(f"{label} {chapter} 第 {edition['version']} 版为空，未计正文覆盖")
            continue
        if chapter in target_ids and req.end:
            begin, end = selection_bounds(req, paragraphs)
        else:
            begin, end = (
                (0, 0),
                (len(paragraphs) - 1, len(paragraphs[-1]["text"]) if paragraphs else 0),
            )
        for i, p in enumerate(paragraphs):
            order = len(rows)
            row = Span(
                f"p{order + 1}",
                chapter,
                edition["version"],
                p["id"],
                edition["volume_id"],
                order,
                0,
                p["text"],
                "\n" if i else "",
                order_by_id.get(chapter),
                number,
            )
            if (chapter, p["id"]) in indexes:
                raise ScopeError("同章段号重复")
            if chapter in target_ids and begin[0] <= i <= end[0]:
                selected = row.trim(
                    begin[1] if i == begin[0] else 0, end[1] if i == end[0] else row.end
                )
                if not target:
                    selected = replace(selected, separator="")
                target.append(selected)
                if req.context == "target":
                    row = selected
                elif req.context == "prefix":
                    row = row.trim(0, selected.end)
                if req.context != "target" and selected.start:
                    lead.append(row.trim(0, selected.start))
            elif not target and req.context != "target":
                lead.append(row)
            elif req.context != "book":
                continue
            rows.append(row)
            indexes[(chapter, p["id"])] = row

    aliases = defaultdict(set)
    anchors = defaultdict(set)
    indexed_scenes = set()
    if req.context == "book" and req.scope != "outline":
        gaps.extend(memory.get("gaps", []))
        for item in memory.get("items", []):
            terms = {item["name"], *item.get("aliases", [])} - {""}
            matched = set()
            for p in item["paragraphs"]:
                row = indexes.get((str(p["chapter_id"]), str(p["paragraph_id"])))
                if row and row.version == p["version"]:
                    matched.add(row.ref)
                elif "记忆含旧版锚点，已排除" not in gaps:
                    gaps.append("记忆含旧版锚点，已排除")
            if item.get("kind") == "scene":
                # The generic scene label describes coverage only. Grouping every
                # untagged paragraph under it would turn each query into a book scan.
                indexed_scenes.update(matched)
                continue
            if matched:
                unsafe_terms = {name for name in terms if len(name) > 280 or not name.strip()}
                if unsafe_terms:
                    gaps.append("有过长或空白的归并名称，须单独核实")
                for name in terms - unsafe_terms:
                    aliases[name].update(terms - unsafe_terms)
                    anchors[name].update(matched)

    if req.scope in {"character", "storyline"}:
        names = {req.subject.strip()} | aliases[req.subject.strip()]
        hits = {
            s.chapter_id
            for s in target
            if s.ref in anchors[req.subject.strip()] or any(n in s.text for n in names)
        }
        target = [s for s in target if s.chapter_id in hits]
        if len(hits) != len(target_ids):
            gaps.append(
                f"专项仅覆盖识别到相关场景的 {len(hits)} 章，另有 {len(target_ids) - len(hits)} 章未核"
            )
        if req.context != "book":
            gaps.append("未获准调用全书归并，只能按选定称谓核查")
            if req.context == "target":
                rows = target
    if not any(row.text.strip() for row in target):
        raise ScopeError("目标没有可定位的正文或相关场景")
    scope = Scope(target, rows, lead, gaps, {r.ref: r for r in rows}, aliases, anchors)
    scope.indexed_scenes = indexed_scenes
    scope.missing_prefix = missing_prefix
    scope.missing_target = missing_target
    return scope


def pieces(row: Span, budget: int):
    """Prefer a complete paragraph, then sentence, then an intact codepoint."""
    if budget < 160:
        raise ModelBlocked("可用窗口不足以容纳一个段落标记")
    while len(packed(row.visible())) > budget:
        low = 0
        high = min(len(row.text), budget)
        while low < high:
            mid = (high + low + 1) // 2
            if len(packed(row.trim(row.start, row.start + mid).visible())) <= budget:
                low = mid
            else:
                high = mid - 1
        if not low:
            raise ModelBlocked("单个码点超出可用窗口")
        boundary = max(row.text.rfind(mark, 0, low) + 1 for mark in "。？！…；\n") or low
        yield row.trim(row.start, row.start + boundary)
        row = row.trim(row.start + boundary, row.end)
    yield row


def windows(rows: list[Span], budget: int):
    result = []
    batch = []
    size = 2
    for row in rows:
        for span in pieces(row, budget - 3):
            cost = len(packed(span.visible())) + 1
            if batch and (size + cost > budget or batch[-1].chapter_id != span.chapter_id):
                result.append(batch)
                batch = []
                size = 2
            batch.append(span)
            size += cost
    if batch:
        result.append(batch)
    return result


def tail(previous: list[Span], chars: int = 240):
    parts = []
    for row in reversed(previous):
        if chars <= 0 or len(parts) >= 6:
            break
        parts.append(row.trim(max(row.start, row.end - chars), row.end))
        chars -= len(row.text)
    return list(reversed(parts))


def reconcile(original: list[Span], batches: list[list[Span]]):
    position = 0
    offset = original[0].start if original else 0
    for batch in batches:
        if not batch:
            raise ModelFailure("核心片为空")
        for row in batch:
            if position >= len(original):
                raise ModelFailure("核心片重复计数")
            expected = original[position]
            if (
                row.start != offset
                or row.end > expected.end
                or row != expected.trim(offset, row.end)
            ):
                raise ModelFailure("连续阅读缺片、错序、重叠或原文变化")
            offset = row.end
            if offset == expected.end:
                position += 1
                if position < len(original):
                    offset = original[position].start
    if position != len(original):
        raise ModelFailure("阅读尚未覆盖全部目标")


def describe(batch):
    first, last = batch[0], batch[-1]
    return f"{first.chapter_id or '大纲'} · {first.paragraph_id}[{first.start}]—{last.paragraph_id}[{last.end}]"


async def load_editions(job, catalog: dict, req: ReviewRequest):
    from fastapi import HTTPException

    from app.platform import chapter

    _, allowed = select_chapters(req, catalog)
    versions = {c["id"]: c["version"] for c in catalog["chapters"]}
    result = []
    for i in range(0, len(allowed), 50):
        async with job.context() as ctx:
            for chapter_id in allowed[i : i + 50]:
                try:
                    result.append(await chapter(ctx, UUID(chapter_id), versions[chapter_id]))
                except HTTPException as exc:
                    if exc.status_code != 404:
                        raise
                    raise ScopeError(
                        f"冻结目录的章节 {chapter_id} 第 {versions[chapter_id]} 版已缺失，未完成审读"
                    ) from None
    return result
