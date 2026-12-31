"""A search label describes the highlighted occurrence, not the whole excerpt."""

import pytest

from .test_lookup import search

APPEAR = "出场候选"
RAW = "原文命中"
DOUBT = "否定或待核反例"
SPOKEN = "说法或转述"


@pytest.mark.parametrize("indexed", [False, True])
async def test_local_search_labels(book, indexed):
    cases = [
        ("高晋推开院门。田馨回忆起孙老。", APPEAR),
        ("田馨提到孙老，高晋推开院门。", APPEAR),
        ("柜台上没有茶杯；高晋推开院门。", APPEAR),
        ("高晋推开院门又想起孙老。", APPEAR),
        ("高晋却没有推开院门。", DOUBT),
        ("高晋随后推开院门。", APPEAR),
        ("高晋又想起孙老。", APPEAR),
        ("高晋也说出了实情。", APPEAR),
        ("“高晋推开院门。”田馨否认了这一说法。", DOUBT),
        ("“高晋推开院门。”田馨没有否认这一说法。", SPOKEN),
        ("“高晋推开院门。”田馨否认了另一个说法。", SPOKEN),
        ("高晋并没有推开院门。", DOUBT),
        ("高晋昨天没有推开院门。", DOUBT),
        ("田馨说罢转身，高晋推开院门。", APPEAR),
        ("田馨回忆道：“茶凉了。高晋推开院门。”", "回忆"),
        ("田馨回忆起孙老而高晋推开院门。", APPEAR),
        ("当年，高晋推开院门。", "回忆"),
        ("高晋推开院门却没有说话。", APPEAR),
        ("高晋推开院门，田馨说：“孙老没有来。”", APPEAR),
        ("“没有茶杯。”高晋推开院门。", APPEAR),
        ("高晋说：“我想起孙老了。”", APPEAR),
        ("高晋回忆起孙老。", APPEAR),
        ("回忆起高晋推开院门。", "回忆"),
        ("田馨提到了高晋的名字。", "提及"),
        ("田馨说：“雨停了。高晋推开院门。”", SPOKEN),
        ("田馨说：“叫他‘高晋’吧。”", SPOKEN),
        ("田馨说，高晋推开院门。", SPOKEN),
        ("如果雨停了，高晋就推开院门。", DOUBT),
        ("高晋没有推开院门。", DOUBT),
        ("高晋推开院门。这句话不是真的。", DOUBT),
        ("高晋推开院门。这个名字是假的。", APPEAR),
        ("高晋推开院门。田馨提到高晋。", APPEAR),
        ("田馨提到高晋。高晋推开院门。", "提及"),
    ]
    await book.append(*(text for text, _ in cases))
    if indexed:
        await book.work()
    results = await search(book, "高晋")
    assert results["total"] == len(cases)
    labels = {}
    for hit in results["results"]:
        evidence = hit["evidence"][0]
        text = evidence["context"]
        assert evidence["start"] == text.index("高晋")
        assert evidence["quote"] == "高晋"
        labels[text] = hit["kind"]
    assert labels == dict(cases)


async def test_object_search_scopes(book):
    cases = [
        ("店里没有客人。桌上放着一把铜尺。", RAW),
        ("“没见过。”他拿起铜尺，想起旧事。", RAW),
        ("他没有拿走茶杯，却拿走了铜尺。", RAW),
        ("他没有拿走茶杯而是拿走了铜尺。", RAW),
        ("田馨回忆起铜尺。", "回忆"),
        ("田馨提起铜尺。", "提及"),
        ("他记得茶杯随后拿起铜尺。", RAW),
        ("田馨说道，桌上放着铜尺。", SPOKEN),
        ("桌上放着铜尺。这只是传闻。", SPOKEN),
        ("没有找到铜尺。", DOUBT),
        ("田馨否认“桌上有‘铜尺’”。", DOUBT),
        ("“桌上有铜尺。”这句话已被否认。", DOUBT),
        ("“桌上有铜尺。”田馨没有回答。", SPOKEN),
        ("如果下雨，就把铜尺收起来。", DOUBT),
    ]
    chapter = await book.append(*(text for text, _ in cases))
    await book.work()
    hits = (await search(book, "铜尺"))["results"]
    assert {h["evidence"][0]["context"]: h["kind"] for h in hits} == dict(cases)
    visible = "“桌上有铜尺。”"
    paragraph = next(p for p in chapter["paragraphs"] if p["text"].startswith(visible + "这句话"))
    cut = {"through": chapter["id"], "paragraph_id": paragraph["id"], "offset": len(visible)}
    last = next(
        h
        for h in (await search(book, "铜尺", **cut))["results"]
        if h["evidence"][0]["paragraph_id"] == cut["paragraph_id"]
    )
    assert last["kind"] == SPOKEN
    assert "否认" not in str(last)
