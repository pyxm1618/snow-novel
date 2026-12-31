"""A direct correction is checked against the actual event, even without an index row."""

import pytest
from test_boundaries import add_chapter
from test_dated_counterevidence import ACTION, commercial_check, install
from test_reading import book, request
from test_revisions import edit
from test_worker import begin

from app.editorial.assessment import Fact
from app.editorial.premises import named_denial
from app.editorial.reading import Locator, assemble, citation

CORRECTION = "第七日傍晚，上一章写的林舟封存铜匣是假的。"


@pytest.mark.parametrize(
    "text,expected",
    [
        (CORRECTION, True),
        (f"上一章写的“{ACTION}”是假的。", True),
        ("第七日，上一章所写的“第五日午夜，林舟封存铜匣。”并不属实。", True),
        ("上一章所写的第七日午夜，林舟封存铜匣是假的。", False),
        ("上一章所写的第五日正午，林舟封存铜匣是假的。", False),
        ("第七日，上一章所写的林舟没有封存铜匣是假的。", False),
        ("第七日，上一章所写的林舟封存铜匣的理由是假的。", False),
        ("上一章写的林舟封存铜匣是假的，才怪。", False),
    ],
)
async def test_correction_only_holds_the_dependent_grade(manuscript, provider, text, expected):
    m = await edit(manuscript, ACTION)
    later = await add_chapter(m, "风雪停了。" + text)
    install(provider, {"ref": "p1", "quote": "封存了铜匣"}, positive=True, judgment=ACTION)
    report = await begin(m, context="book")
    assert text in str(commercial_check(provider)["sources"])
    lit, comm = report["findings"]
    assert lit["status"] == "verified" and lit["id"] in report["first_screen"]
    assert (comm["status"] == "pending") == expected
    assert (comm["id"] not in report["first_screen"]) == expected
    assert [g["score"] for g in report["assessments"]] == [7, None if expected else 7]
    if expected:
        [counter] = comm["counter"]
        [p] = later[2]["paragraphs"]
        assert counter["chapter_id"] == later[2]["id"] and counter["version"] == later[2]["version"]
        assert counter["paragraph_id"] == p["id"]
        assert text == counter["quote"] == p["text"][counter["start"] : counter["end"]]
        assert all(
            comm["id"] not in str(payload)
            for name, payload, _ in provider.calls
            if name in {"Grading", "Selection"}
        )
    else:
        assert not comm["counter"]


@pytest.mark.parametrize(
    "witness,reference,expected",
    [
        ("搬走了木架", "搬走木架", True),
        ("搬走木架", "搬走了木架", True),
        ("搬走了木架", "搬走木架上的书", False),
        ("搬走了木架", "拆掉木架", False),
        ("搬走了木架", "搬走过木架", False),
        ("没有搬走木架", "没有搬走木架", True),
        ("没有搬走木架", "搬走木架", False),
        ("搬走了木架，路人不语", "搬走木架", False),
        ("搬走了木架", "搬走木架，路人不语", False),
        ("可能搬走了木架", "搬走木架", False),
    ],
)
def test_literal_action_is_scoped_to_the_verified_verb_and_object(witness, reference, expected):
    fact = Fact(
        subject="云帆",
        predicate="搬走",
        object="木架",
        source=0,
        channel="objective",
        time="此刻",
        positive=not witness.startswith("没有"),
    )
    original = f"云帆{witness}。"
    denial = f"上一回所写的云帆{reference}是假的。"
    catalog = book([[original], [denial]])
    rows = assemble(request(catalog, context="book"), catalog, catalog["chapters"], {}).context
    source = citation(Locator(ref="p1", quote=original), rows)
    assert (named_denial(fact, source, rows) is not None) == expected


@pytest.mark.parametrize(
    "extra,correction,expected",
    [
        ("第六日，林舟封存铜匣。", CORRECTION, False),
        ("第六日，林舟封存铜匣。", f"上一章写的“{ACTION}”是假的。", True),
        ("林舟封存了铜匣，林舟封存了铜匣。", CORRECTION, False),
        ("此处的林舟只是同名，并非同一人。", CORRECTION, False),
        ("“林舟封存了铜匣。”", CORRECTION, True),
        ("林舟没有封存铜匣。", CORRECTION, True),
        ("风停了。", "他说：“" + CORRECTION + "”", False),
        ("风停了。", CORRECTION + "上一句是假的。", False),
    ],
)
def test_visible_collisions_and_speech(extra, correction, expected):
    fact = Fact(
        subject="林舟",
        predicate="封存",
        object="铜匣",
        source=0,
        channel="objective",
        time="第五日午夜",
        positive=True,
    )
    catalog = book([[ACTION, extra], [correction]])
    rows = assemble(request(catalog, context="book"), catalog, catalog["chapters"], {}).context
    source = citation(Locator(ref="p1", quote=ACTION), rows)
    assert (named_denial(fact, source, rows) is not None) == expected
