"""Identity-only unit fixtures; actual archived provider replays are separate."""

import json
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.editorial.contracts import ReviewRequest
from app.editorial.policy import digest
from app.editorial.reading import assemble
from benchmarks.review.m2_task_identity import (
    browser_binding,
    browser_task_plan,
    verify_task_identity,
)


def identifier(n):
    return str(UUID(int=n, version=4))


def identity_fixture():
    chapter = {
        "id": identifier(1),
        "version": 2,
        "paragraphs": [
            {"id": identifier(2), "text": "窗边有一盏灯。"},
            {"id": identifier(3), "text": "风停了。"},
        ],
    }
    req = ReviewRequest(
        operation_id=identifier(4),
        chapter_id=chapter["id"],
        version=chapter["version"],
        scope="chapter",
        revision=2,
        memory_version=2,
        goal="节奏",
        allow_model=True,
    )
    request = req.model_dump(mode="json")
    edition = {**chapter, "volume_id": None}
    catalog = {
        "id": identifier(5),
        "chapters": [{"id": chapter["id"], "version": 2}],
        "revision": 2,
        "memory_version": 2,
        "catalog_version": 1,
        "profile_version": 0,
    }
    scope = assemble(req, {"chapters": [edition]}, [edition], {})
    run = identifier(6)
    report = {
        **{
            key: request[key]
            for key in ("chapter_id", "version", "scope", "mode", "revision", "memory_version")
        },
        "kind": "review",
        "stage": "published",
        "status": "partial",
        "error": None,
        "run_id": run,
        "parent_id": None,
        "parent_revision": None,
        "report_revision": 1,
        "feedback": [],
        "created_at": "2027-01-01T00:00:00Z",
        "settings": {"profile_version": 0, "goal": req.goal},
        "model": "deepseek-flash",
        "request": request,
        "front": [],
        "findings": [],
        "assessments": [],
        "first_screen": [],
        "gaps": ["待核"],
        "usage": {"calls": 1, "input_tokens": 1, "output_tokens": 1, "unknown": False},
    }
    body = json.dumps(
        {
            "model": report["model"],
            "thinking": {"type": "enabled"},
            "messages": [{"content": "synthetic"}, {"content": "{}"}],
        }
    )
    raw = "{}"
    wire = [
        {
            "request": body,
            "reply": {
                "id": "synthetic-receipt",
                "model": report["model"],
                "choices": [{"message": {"content": raw}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        }
    ]
    call = {
        "provider_id": "synthetic-receipt",
        "id": identifier(7),
        "model": report["model"],
        "model_revision": None,
        "status": "received",
        "answer_hash": digest(raw),
        "raw_wire_sha256": digest(raw.encode()),
        "input_hash": digest(body.encode()),
        "input_tokens": 1,
        "output_tokens": 1,
        "started_at": "2027-01-01T00:00:01Z",
        "finished_at": "2027-01-01T00:00:02Z",
    }
    trace = {
        "revision": 2,
        "memory_version": 2,
        "profile_version": 0,
        "catalog_version": 1,
        "context": [chapter["id"]],
        "target": [row.anchor() for row in scope.target],
        "comparisons": [],
        "reports": [
            {
                "source_run_id": run,
                **{
                    key: report[key]
                    for key in (
                        "settings",
                        "front",
                        "findings",
                        "assessments",
                        "first_screen",
                        "gaps",
                    )
                },
            }
        ],
        "calls": [call],
        "events": [{"stage": "published", "report_revision": 1, "at": "2027-01-01T00:00:03Z"}],
    }
    visible = [p["text"] for p in chapter["paragraphs"]]
    plan = SimpleNamespace(
        model=report["model"],
        thinking=True,
        max_tokens=req.max_tokens,
        goal=req.goal,
        visible=visible,
        edition_sha256=digest(visible),
        chapter_version=2,
        book_id=catalog["id"],
    )
    cap = {"chapter": chapter, "catalog": catalog, "report": report, "trace": trace, "wire": wire}
    binding = {
        "run_id": run,
        "report_revision": 1,
        "chapter_id": chapter["id"],
        "chapter_version": 2,
        "save_http": 200,
        "original_reads_equal": True,
        "interaction_control": None,
    }
    screen = {
        "run_id": run,
        "report_revision": 1,
        "scroll_y": 0,
        "panel_scroll": 0,
        "ui_received_same_first_report": True,
        "browser_fault": None,
    }
    return plan, cap, binding, screen


def test_identity_without_assignment_is_explicitly_internal_only():
    plan, cap, _, _ = identity_fixture()
    assert verify_task_identity(None, cap, cap["chapter"])["scope"] == "internal_consistency_only"
    with pytest.raises(RuntimeError, match="Missing independent"):
        verify_task_identity(None, cap, cap["chapter"], require_assignment=True)
    matched = verify_task_identity(plan, cap, cap["chapter"], require_assignment=True)
    assert matched["scope"] == "assigned_task" and matched["book_scope"] == "assigned"


@pytest.mark.parametrize(
    "field,value",
    [
        ("goal", "人物"),
        ("chapter_version", 3),
        ("book_id", identifier(71)),
        ("mode", "focused"),
        ("context", "target"),
        ("criteria", ["新标准"]),
        ("edition_sha256", "0" * 64),
        ("owner_id", identifier(70)),
    ],
)
def test_explicit_task_fields_are_not_overwritten(field, value):
    plan, cap, _, _ = identity_fixture()
    setattr(plan, field, value)
    with pytest.raises(RuntimeError):
        verify_task_identity(plan, cap, cap["chapter"], require_assignment=True)


def test_same_count_and_digest_of_another_assignment_is_not_actual_text():
    plan, cap, _, _ = identity_fixture()
    plan.visible = list(reversed(plan.visible))
    plan.edition_sha256 = digest(plan.visible)
    with pytest.raises(RuntimeError, match="assigned ordered target text"):
        verify_task_identity(plan, cap, cap["chapter"], require_assignment=True)


@pytest.mark.parametrize(
    "field,value",
    [
        ("chapter_id", identifier(8)),
        ("save_http", 201),
        ("report_revision", True),
        ("original_reads_equal", 1),
        ("chapter_version", 3),
        ("interaction_control", "other"),
    ],
)
def test_browser_binding_is_independently_exact(field, value):
    _, cap, binding, screen = identity_fixture()
    assert (
        browser_binding(cap, screen, binding, interaction_control=None, browser_fault=None)
        == binding
    )
    altered = deepcopy(binding)
    altered[field] = value
    with pytest.raises(RuntimeError, match="browser first binding"):
        browser_binding(cap, screen, altered, interaction_control=None, browser_fault=None)


def test_only_created_local_edition_can_fill_missing_version_and_plan_never_mutates():
    plan, cap, _, _ = identity_fixture()
    known = browser_task_plan(plan, cap["chapter"], created_book_id=cap["catalog"]["id"])
    assert known.chapter_version == plan.chapter_version == 2 and known is not plan
    plan.chapter_version = 3
    unchanged = browser_task_plan(plan, cap["chapter"], created_book_id=cap["catalog"]["id"])
    assert unchanged.chapter_version == plan.chapter_version == 3
    with pytest.raises(RuntimeError, match="assigned chapter version"):
        verify_task_identity(unchanged, cap, cap["chapter"], require_assignment=True)
    del plan.chapter_version
    with pytest.raises(RuntimeError, match="observed local creation"):
        browser_task_plan(plan, cap["chapter"])
    generated = browser_task_plan(plan, cap["chapter"], created_book_id=cap["catalog"]["id"])
    assert generated.chapter_version == 2 and not hasattr(plan, "chapter_version")
