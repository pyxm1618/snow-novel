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
    _inspect_task_metadata,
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
    inspection = _inspect_task_metadata(None, cap, cap["chapter"])
    assert inspection["scope"] == "metadata_consistency_only"
    assert inspection["verification"] == "unverified_metadata_only"
    assert not inspection["assignment_fields_complete"]
    with pytest.raises(RuntimeError, match="Missing independent"):
        verify_task_identity(None, cap, cap["chapter"], require_assignment=True)
    matched = _inspect_task_metadata(plan, cap, cap["chapter"], require_assignment=True)
    assert (
        matched["scope"] == "metadata_consistency_only"
        and matched["book_scope"] == "specified_metadata_only"
    )
    assert (
        matched["assignment_fields_complete"]
        and matched["verification"] == "unverified_metadata_only"
    )
    # Metadata-only unit fixtures have no actual complete protocol or report.
    # A matching metadata inspection cannot promote them to assigned_task.
    with pytest.raises((RuntimeError, ValueError, KeyError)):
        verify_task_identity(plan, cap, cap["chapter"], require_assignment=True)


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


def test_coherent_new_goal_metadata_with_old_wire_stays_unverified():
    plan, cap, _, _ = identity_fixture()
    old_goal = plan.goal
    # The structurally consistent request hash belongs to a previous goal.
    # A low-level matching header cannot establish actual product replay.
    body = json.loads(cap["wire"][0]["request"])
    body["messages"][1]["content"] = json.dumps({"goal": old_goal}, ensure_ascii=False)
    cap["wire"][0]["request"] = json.dumps(body, ensure_ascii=False)
    cap["trace"]["calls"][0]["input_hash"] = digest(cap["wire"][0]["request"].encode())
    plan.goal = "另一项合成任务"
    cap["report"]["request"]["goal"] = plan.goal
    cap["report"]["settings"]["goal"] = plan.goal
    cap["trace"]["reports"][0]["settings"]["goal"] = plan.goal
    inspection = _inspect_task_metadata(plan, cap, cap["chapter"], require_assignment=True)
    assert inspection["assignment_fields_complete"]
    assert inspection["verification"] == "unverified_metadata_only"
    assert inspection["scope"] != "assigned_task"
    # This identity-only fixture deliberately lacks the real product chain.
    # Public verification must never promote it just because the headers match.
    with pytest.raises((RuntimeError, ValueError, KeyError)):
        verify_task_identity(plan, cap, cap["chapter"], require_assignment=True)


@pytest.mark.parametrize("trusted", [False, True])
def test_collector_uses_this_replays_verification_not_raw_file_presence(
    tmp_path, monkeypatch, trusted
):
    """Unit test of collector state, separate from true archived replay tests."""
    from benchmarks.review import m2_route_test as route

    def simulate_failure(out, wire, plan, control, created_book_id, mark_identity_verified):
        (out / "raw-first-observation.json").write_text("{}")
        # Both arms contain a raw file. Only the second represents a verified
        # identity followed by a later measurement assertion error.
        (out / "raw-first-seal.json").write_text("{}")
        if trusted:
            mark_identity_verified()
        raise RuntimeError("synthetic collector sequencing failure")

    monkeypatch.setattr(route, "_seal_first", simulate_failure)
    with pytest.raises(RuntimeError, match="collector sequencing failure"):
        route.seal_first(tmp_path, [], None, None, None)
    failure = json.loads((tmp_path / "first-validation-failure.json").read_text())
    assert failure["raw_evidence_saved"] and failure["raw_first_sealed"] is trusted
    assert failure["identity_status"] == (
        "exact_request_receipt_replay" if trusted else "unverified_raw_only"
    )
    assert failure["anonymous_admission"] is False
    assert (tmp_path / "raw-first-observation.json").is_file()


@pytest.mark.parametrize("seals", [False, True])
@pytest.mark.parametrize("role", [False, True])
def test_old_metadata_compatibility_never_certifies_actual_replay(seals, role):
    plan, cap, _, _ = identity_fixture()
    if seals:
        cap["trace"]["seals"] = []
    if role:
        cap["wire"][0]["reply"]["choices"][0]["message"]["role"] = "assistant"
    inspection = _inspect_task_metadata(plan, cap, cap["chapter"], require_assignment=True)
    assert inspection["scope"] == "metadata_consistency_only"
    assert inspection["verification"] == "unverified_metadata_only"
    assert inspection["assignment_fields_complete"]
    with pytest.raises((RuntimeError, ValueError, KeyError)):
        verify_task_identity(plan, cap, cap["chapter"], require_assignment=True)


@pytest.mark.parametrize("status", ["invalid", "reserved"])
@pytest.mark.parametrize("seals", [False, True])
def test_bad_or_unknown_receipt_never_borrows_metadata_compatibility(status, seals):
    plan, cap, _, _ = identity_fixture()
    call = cap["trace"]["calls"][0]
    call.update(status=status, stage="first_revision_check", key="commercial.first_revision_check.fixture")
    cap["wire"][0]["reply"]["choices"][0]["message"]["role"] = "assistant"
    if seals:
        cap["trace"]["seals"] = []
    with pytest.raises(RuntimeError, match="receipt mismatch"):
        _inspect_task_metadata(plan, cap, cap["chapter"], require_assignment=True)


def test_metadata_role_compatibility_is_not_explicit_wrong_role_or_actual_receipt():
    from benchmarks.review.trace import exchanges

    plan, cap, _, _ = identity_fixture()
    # The strict actual receipt inspector cannot accept the legacy role omission.
    cap["trace"]["seals"] = []
    with pytest.raises(RuntimeError, match="receipt mismatch"):
        exchanges(cap["report"], cap["trace"], cap["wire"], allow_optional_rejections=True)
    cap["wire"][0]["reply"]["choices"][0]["message"]["role"] = "user"
    with pytest.raises(RuntimeError, match="receipt mismatch"):
        _inspect_task_metadata(plan, cap, cap["chapter"], require_assignment=True)


@pytest.mark.parametrize("tamper", ["none", "receipt", "hash", "missing_role", "wrong_disposition", "null_ledger"])
def test_optional_rejection_proof_still_binds_its_actual_identified_receipt(tamper):
    from app.editorial.policy import ReturnedAnswerRejected

    plan, cap, _, _ = identity_fixture()
    call = cap["trace"]["calls"][0]
    call.update(status="invalid", stage="first_revision_check", key="commercial.first_revision_check.fixture")
    msg = cap["wire"][0]["reply"]["choices"][0]["message"]
    msg["role"] = "assistant"
    proof = ReturnedAnswerRejected(call, "invalid_return", "").proof
    cap["trace"]["seals"] = [{"stage": "first_revision_result", "status": "held", "rejected_return": proof}]
    if tamper == "receipt":
        proof["receipt"] = identifier(8)
    elif tamper == "hash":
        proof["answer_hash"] = "0" * 64
    elif tamper == "missing_role":
        del msg["role"]
    elif tamper == "wrong_disposition":
        cap["trace"]["seals"][0]["status"] = "retained"
    elif tamper == "null_ledger":
        cap["trace"]["seals"] = None
    if tamper == "none":
        inspection = _inspect_task_metadata(plan, cap, cap["chapter"], require_assignment=True)
        assert inspection["verification"] == "unverified_metadata_only"
        with pytest.raises((RuntimeError, KeyError, ValueError)):
            verify_task_identity(plan, cap, cap["chapter"], require_assignment=True)
    else:
        with pytest.raises(RuntimeError):
            _inspect_task_metadata(plan, cap, cap["chapter"], require_assignment=True)
