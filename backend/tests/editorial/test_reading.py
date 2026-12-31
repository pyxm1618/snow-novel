from dataclasses import replace
from uuid import uuid4

import pytest

from app.editorial.contracts import ReviewRequest
from app.editorial.policy import ModelFailure, packed
from app.editorial.reading import (
    Locator,
    ScopeError,
    assemble,
    citation,
    reconcile,
    select_chapters,
    selection_bounds,
    windows,
)


def book(texts):
    editions = [
        {
            "id": str(uuid4()),
            "volume_id": str(uuid4()),
            "version": 2,
            "paragraphs": [{"id": str(uuid4()), "text": s} for s in chapter],
        }
        for chapter in texts
    ]
    return {"profile": {"outline": "尚未写成的安排"}, "profile_version": 1, "chapters": editions}


def request(catalog, **changes):
    chapter = catalog["chapters"][0]
    return ReviewRequest.model_validate(
        {
            "scope": "chapter",
            "operation_id": uuid4(),
            "chapter_id": chapter["id"],
            "version": chapter["version"],
            **changes,
        }
    )


def test_missing_duplicate_and_moved_windows_fail():
    c = book([["甲。" * 400, "", "他没" + "有来。" * 250, "乙" * 800]])
    scope = assemble(request(c), c, c["chapters"], {})
    batches = windows(scope.target, 430)
    assert len(batches) > 5
    reconcile(scope.target, batches)
    assert all(len(packed([s.visible() for s in part])) <= 430 for part in batches)
    for damaged in [
        batches[:-1],
        batches[:2] + batches[3:],
        batches[:1] + batches,
        [batches[1], batches[0], *batches[2:]],
        [[replace(batches[0][0], text="变")], *batches[1:]],
    ]:
        with pytest.raises(ModelFailure):
            reconcile(scope.target, damaged)


def test_same_prefix_same_visible_input():
    visible = []
    for suffix in ["后来他到了", "外星船进入轨道"]:
        c = book([["𠮷🙂还在等。" + suffix], [suffix]])
        c["profile"]["goal"] = suffix
        c["chapters"][1]["title"] = suffix
        paragraph = c["chapters"][0]["paragraphs"][0]
        req = request(c, end={"paragraph_id": paragraph["id"], "offset": 6})
        assert select_chapters(req, c) == ([str(req.chapter_id)],) * 2
        scope = assemble(req, c, c["chapters"][:1], {"items": [{"name": suffix}]})
        assert scope.context[0].text == "𠮷🙂还在等。"
        visible.append(packed([s.visible() for s in scope.target]))
        assert suffix.encode() not in visible[-1]
        item = citation(Locator(ref="p1", quote="还在"), scope.target)
        assert item.start == 2 and item.end == 4 and suffix not in item.context
    assert visible[0] == visible[1]


def test_no_quote_relocation_across_paragraphs_or_versions():
    c = book([["他回头。他回头。", "另一个人。"]])
    scope = assemble(request(c), c, c["chapters"], {})
    for loc in [
        Locator(ref="p1", quote="回头"),
        Locator(ref="p2", quote="回头"),
        Locator(ref="p1", quote="回头", start=2),
    ]:
        with pytest.raises(ScopeError):
            citation(loc, scope.target)
    anchored = citation(Locator(ref="p1", quote="回头", start=5), scope.target)
    assert scope.locate(anchored) == anchored
    with pytest.raises(ScopeError):
        scope.locate(anchored.model_copy(update={"version": 3}))


def test_scope_authorization_and_outline():
    c = book([["禁止甲", "新生", "在这里。禁止乙"], ["关闭"]])
    first = c["chapters"][0]["paragraphs"]
    req = request(
        c,
        scope="selection",
        context="target",
        start={"paragraph_id": first[1]["id"], "offset": 0},
        end={"paragraph_id": first[2]["id"], "offset": 4},
    )
    scope = assemble(req, c, c["chapters"][:1], {})
    assert scope.target == scope.context and [s.text for s in scope.target] == ["新生", "在这里。"]
    with pytest.raises(ScopeError):
        assemble(req, c, c["chapters"], {})
    with pytest.raises(ScopeError):
        selection_bounds(req, first[1:2])
    outline = assemble(request(c, scope="outline"), c, [], {})
    assert (
        outline.target[0].chapter_id is None and outline.target[0].text == c["profile"]["outline"]
    )


def test_ordered_range_and_cross_volume_aliases():
    c = book([["老钟"], ["别处"], ["阿洛回家"]])
    first, _, last = c["chapters"]
    req = request(c, scope="range", end_chapter_id=last["id"])
    assert select_chapters(req, c)[0] == [v["id"] for v in c["chapters"]]
    with pytest.raises(ScopeError):
        select_chapters(req.model_copy(update={"version": 3}), c)
    req = request(c, scope="character", subject="钟洛", context="book")
    memory = {
        "items": [
            {
                "name": "钟洛",
                "aliases": ["阿洛"],
                "paragraphs": [
                    {
                        "chapter_id": first["id"],
                        "version": 2,
                        "paragraph_id": first["paragraphs"][0]["id"],
                    }
                ],
            }
        ]
    }
    scope = assemble(req, c, c["chapters"], memory)
    assert [s.text for s in scope.target] == ["老钟", "阿洛回家"] and scope.gaps
