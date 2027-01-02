"""First-report identity, independent assignment and browser sealing boundaries.

This is engineering measurement, not admission of editorial quality. Raw
partial reports remain diagnosable. Only an actual supplied, matched text,
goal and edition can support a task-bound seal.
"""

import json
from types import SimpleNamespace
from uuid import UUID

from app.editorial.contracts import ReviewRequest
from app.editorial.policy import digest
from app.editorial.reading import assemble
from benchmarks.exercise import require
from benchmarks.review.replay import evidence_time, first_publication, same
from benchmarks.review.trace import exchanges, response_content

# An external plan may explicitly constrain any of these actual request fields.
REQUEST_FIELDS = (
    "scope",
    "mode",
    "context",
    "reader_profile",
    "start",
    "end",
    "subject",
    "chapter_type",
    "criteria",
    "standard_options",
    "allow_model",
    "allow_pro",
    "volume_id",
    "end_chapter_id",
    "revision",
    "memory_version",
    "operation_id",
    "chapter_id",
    "version",
    "goal",
    "max_tokens",
)
BROWSER_REQUEST = {
    "scope": "chapter",
    "mode": "full",
    "context": "prefix",
    "reader_profile": "general",
    "start": None,
    "end": None,
    "subject": "",
    "chapter_type": "",
    "criteria": [],
    "standard_options": None,
    "allow_model": True,
    "allow_pro": False,
    "volume_id": None,
    "end_chapter_id": None,
}


def _uuid(value):
    return isinstance(value, str) and str(UUID(value)) == value


def _scope(chapter, request):
    require(
        _uuid(chapter["id"]) and type(chapter["version"]) is int and chapter["version"] > 0,
        "Invalid chapter edition identity",
    )
    paragraphs = chapter["paragraphs"]
    require(
        paragraphs
        and all(_uuid(p["id"]) for p in paragraphs)
        and len({p["id"] for p in paragraphs}) == len(paragraphs),
        "Invalid paragraph identities",
    )
    edition = {**chapter, "volume_id": None}
    return assemble(request, {"chapters": [edition]}, [edition], {})


def _inspect_task_metadata(plan, capture, chapter, *, require_assignment=False):
    """Check metadata and original bytes, never confer trusted task identity.

    Mutually matching plan/API/trace metadata can describe the wrong task
    while the original wire belongs to another. Only exact protocol replay
    may promote this explicitly unverified inspection.
    """
    report, trace, wire = (capture[k] for k in ("report", "trace", "wire"))
    req = ReviewRequest.model_validate(report["request"])
    request = req.model_dump(mode="json")
    same(report["request"], request, "actual first request")
    publication = first_publication(capture)
    require(
        report["kind"] == "review"
        and report["stage"] == "published"
        and report["status"] in {"partial", "complete"}
        and report["error"] is None
        and report["parent_id"] is report["parent_revision"] is None
        and not report["feedback"]
        and _uuid(report["run_id"])
        and not trace["comparisons"]
        and req.scope == "chapter"
        and req.context in {"prefix", "target"}
        and request["chapter_id"] == chapter["id"]
        and request["version"] == chapter["version"],
        "Not an actual independent first chapter report",
    )
    for name in ("chapter_id", "version", "mode", "scope", "revision", "memory_version"):
        same(report[name], request[name], "report/request identity: " + name)
    for name in ("revision", "memory_version"):
        same(trace[name], report[name], "trace/request identity: " + name)
    same(trace["profile_version"], report["settings"]["profile_version"], "profile identity")
    require(
        len(trace["reports"]) == 1 and trace["reports"][0]["source_run_id"] == report["run_id"],
        "First publication/run identity mismatch",
    )
    for name in ("front", "findings", "assessments", "first_screen", "gaps", "settings"):
        same(trace["reports"][0][name], report[name], "first publication: " + name)
    scope = _scope(chapter, req)
    anchors = [row.anchor() for row in scope.target]
    require(not scope.lead, "Unexpected lead in assigned single chapter")
    same(trace["context"], [chapter["id"]], "assigned chapter context")
    same(trace["target"], anchors, "assigned chapter range, paragraph order or target hash")
    if "chapter" in capture:
        original = capture["chapter"]
        require(
            (original["id"], original["version"]) == (chapter["id"], chapter["version"]),
            "Captured chapter identity mismatch",
        )
        same(
            [row.anchor() for row in _scope(original, req).target], anchors, "captured source range"
        )
    visible = [row.text for row in scope.target]
    catalog = capture.get("catalog")
    if catalog is not None:
        require(
            _uuid(catalog["id"])
            and len(catalog["chapters"]) == 1
            and (catalog["chapters"][0]["id"], catalog["chapters"][0]["version"])
            == (chapter["id"], chapter["version"]),
            "Actual saved book/catalog identity mismatch",
        )
        same(catalog["chapters"][0]["version"], chapter["version"], "catalog chapter version")
        for name in ("revision", "memory_version", "catalog_version", "profile_version"):
            same(catalog[name], trace[name], "catalog/trace snapshot: " + name)
    seen = exchanges(report, trace, wire, allow_optional_rejections=True, metadata_only=True)
    same(
        [call["id"] for call, _, _ in seen],
        [call["id"] for call in trace["calls"]],
        "receipt order",
    )
    at = evidence_time(report["created_at"])
    for (call, _, parsed), item in zip(seen, wire, strict=True):
        raw = response_content(item["reply"], metadata_only=parsed is not None and call["status"] == "received")
        require(
            _uuid(call["id"])
            and call["model"] == report["model"]
            and call.get("raw_wire_sha256") == (digest(raw.encode()) if raw is not None else None)
            and at
            <= evidence_time(call["started_at"])
            <= evidence_time(call["finished_at"])
            <= publication,
            "First-report receipt identity, original bytes or timing mismatch",
        )
        at = evidence_time(call["finished_at"])
    assigned = {}
    if plan is not None:
        same(plan.model, report["model"], "assigned model")
        assigned["model"] = plan.model
        if hasattr(plan, "thinking"):
            expected_thinking = {"type": "enabled" if plan.thinking else "disabled"}
            for item in wire:
                same(
                    json.loads(item["request"])["thinking"],
                    expected_thinking,
                    "assigned model mode",
                )
            assigned["thinking"] = plan.thinking
        same(plan.max_tokens, request["max_tokens"], "assigned token budget")
        # Keep the supplied protocol rate for exact later replay. These
        # synthetic values are not evidence of actual supplier billing.
        for name in ("input_cny_per_million", "output_cny_per_million"):
            if hasattr(plan, name):
                assigned[name] = getattr(plan, name)
        for name in REQUEST_FIELDS:
            if hasattr(plan, name):
                same(getattr(plan, name), request.get(name), "assigned request: " + name)
                assigned[name] = getattr(plan, name)
        if hasattr(plan, "request"):
            explicit = plan.request
            require(isinstance(explicit, dict), "Invalid explicit assigned request")
            require(set(explicit) <= set(REQUEST_FIELDS), "Unknown assigned request fields")
            for name, value in explicit.items():
                same(value, request.get(name), "assigned request: " + name)
                assigned[name] = value
        if getattr(plan, "chapter_version", None) is not None:
            same(plan.chapter_version, chapter["version"], "assigned chapter version")
            assigned["chapter_version"] = plan.chapter_version
        if hasattr(plan, "visible"):
            same(list(plan.visible), visible, "assigned ordered target text")
            assigned["visible"] = list(plan.visible)
        if hasattr(plan, "edition_sha256"):
            same(plan.edition_sha256, digest(visible), "assigned edition digest")
            assigned["edition_sha256"] = plan.edition_sha256
        if "goal" in assigned:
            same(assigned["goal"], report["settings"]["goal"], "assigned effective goal")
        for name, actual in (
            ("book_id", catalog and catalog["id"]),
            ("owner_id", catalog and catalog.get("owner_id")),
        ):
            if hasattr(plan, name):
                require(actual is not None, "Assigned " + name + " has no actual receipt")
                same(getattr(plan, name), actual, "assigned " + name)
                assigned[name] = getattr(plan, name)
        if hasattr(plan, "model_revision"):
            require(
                all(call["model_revision"] == plan.model_revision for call, _, _ in seen),
                "Assigned provider revision mismatch",
            )
            assigned["model_revision"] = plan.model_revision
        if hasattr(plan, "source"):
            same(capture.get("source"), plan.source, "assigned provenance")
            assigned["source"] = plan.source
        if "edition_sha256" in capture:
            same(capture["edition_sha256"], digest(visible), "captured edition digest")
        if "plan" in capture and hasattr(plan, "model_dump"):
            same(capture["plan"], digest(plan.model_dump()), "registered assignment hash")
        # Exact arm/build binding remains in blind.independent; an explicitly
        # named build on a diagnostic assignment cannot be ignored either.
        if hasattr(plan, "build"):
            same(capture.get("build"), plan.build, "assigned build")
        elif "build" in capture and hasattr(plan, "current") and hasattr(plan, "candidate"):
            require(
                capture["build"] in (plan.current, plan.candidate), "Unregistered product build"
            )
    complete = {"visible", "edition_sha256", "goal", "chapter_version"} <= set(assigned)
    require(not require_assignment or complete, "Missing independent first-report assignment")
    # Only a digest of the already captured manuscript needs to be copied
    # into the seal; the immutable original keeps its actual text.
    if "visible" in assigned:
        assigned["visible_sha256"] = digest(assigned.pop("visible"))
    return {
        "scope": "metadata_consistency_only",
        "verification": "unverified_metadata_only",
        "assignment_fields_complete": complete,
        "assignment": assigned,
        "chapter_id": chapter["id"],
        "chapter_version": chapter["version"],
        "book_id": catalog["id"] if catalog is not None else None,
        "book_scope": "specified_metadata_only"
        if "book_id" in assigned
        else "observed_only"
        if catalog
        else "unknown",
        "operation_id": request["operation_id"],
        "run_id": report["run_id"],
        "report_revision": report["report_revision"],
        "target_sha256": digest(anchors),
        "edition_sha256": digest(visible),
        "request_sha256": digest(request),
    }


def internal_diagnostic_plan(capture):
    """An internal replay may use the recorded protocol, not infer assignment."""
    request = json.loads(capture["wire"][0]["request"])
    return SimpleNamespace(
        model=request["model"],
        thinking=request["thinking"]["type"] == "enabled",
        max_tokens=capture["report"]["request"]["max_tokens"],
        input_cny_per_million="1",
        output_cny_per_million="4",
    )


def verify_task_identity(plan, capture, chapter, *, require_assignment=False):
    """Return verified identity only after actual request and receipt replay.

    The low-level metadata inspection cannot bless a stale but well-hashed
    wire. Public diagnostics, browser seals and finalization use this exact
    replay path, including for legitimate partial first reports.
    """
    from benchmarks.review.m2_read_replay import verify_diagnostic_product

    if plan is None:
        require(not require_assignment, "Missing independent first-report assignment")
        plan = internal_diagnostic_plan(capture)
    return verify_diagnostic_product(plan, capture, chapter, require_assignment=require_assignment)


def browser_task_plan(plan, chapter, *, created_book_id=None):
    """Copy the browser's synthetic task; bind a newly generated version once."""
    values = dict(vars(plan))
    require(
        all(name in values for name in ("visible", "edition_sha256", "goal")),
        "Missing independent browser assignment",
    )
    for name, expected in BROWSER_REQUEST.items():
        if name in values:
            same(values[name], expected, "assigned browser request: " + name)
        values[name] = expected
    if values.get("chapter_version") is None:
        require(
            created_book_id is not None,
            "Only an observed local creation may bind an unset chapter version",
        )
        values["chapter_version"] = chapter["version"]
    if created_book_id is not None:
        if "book_id" in values:
            same(values["book_id"], created_book_id, "created book identity")
        values["book_id"] = created_book_id
    return SimpleNamespace(**values)


def browser_binding(capture, screen, binding, *, interaction_control, browser_fault):
    report, chapter = capture["report"], capture["chapter"]
    require(capture.get("catalog") is not None, "Missing actual browser catalog")
    expected = {
        "run_id": report["run_id"],
        "report_revision": 1,
        "chapter_id": chapter["id"],
        "chapter_version": chapter["version"],
        "save_http": 200,
        "original_reads_equal": True,
        "interaction_control": interaction_control,
    }
    same(binding, expected, "browser first binding")
    require(
        screen["run_id"] == report["run_id"]
        and type(screen["report_revision"]) is int
        and screen["report_revision"] == 1
        and screen["scroll_y"] == screen["panel_scroll"] == 0
        and screen.get("ui_received_same_first_report") is True,
        "Wrong browser first report identity",
    )
    same(screen.get("browser_fault"), browser_fault, "browser control")
    return expected


def verify_final_browser_identity(out, binding, seal, summary):
    """Rebind sealed evidence to the actual first API and screen, not copies."""
    from hashlib import sha256

    def read(name):
        return json.loads((out / name).read_text())

    raw = read("raw-first-seal.json")
    capture, api = read("capture.json"), read("api-first.json")
    same({k: capture[k] for k in api}, api, "captured first API")
    expected = seal["task_identity"]
    same(raw["task_identity"], expected, "raw/final task identity")
    require(
        expected["scope"] == "assigned_task"
        and expected["verification"] == "exact_request_receipt_replay"
        and summary["first_task_sha256"] == digest(expected),
        "First task assignment was not sealed",
    )
    assigned = expected["assignment"]
    chapter = capture["chapter"]
    # The browser assignment is the whole, saved, one-chapter input. Its
    # exact ordered text was checked before sealing; no new authority is
    # inferred from this diagnostic readback.
    plan = SimpleNamespace(
        **{
            **assigned,
            "visible": [p["text"] for p in chapter["paragraphs"]],
            "max_tokens": assigned["max_tokens"],
        }
    )
    plan = browser_task_plan(plan, chapter)
    actual = verify_task_identity(plan, capture, chapter, require_assignment=True)
    actual["controls"] = expected["controls"]
    same(actual, expected, "reconstructed sealed task")
    checked = browser_binding(capture, read("viewport.json"), binding, **expected["controls"])
    for key, value in checked.items():
        same(raw[key], value, "raw browser first binding: " + key)
        same(seal[key], value, "final browser first binding: " + key)
    require(summary["B"]["report_id"] == checked["run_id"], "Wrong reported first run")
    names = {
        "capture.json",
        "api-first.json",
        "viewport.json",
        "first-screen.png",
        "first-binding.json",
    }
    observation = read("raw-first-observation.json")
    require(
        observation["scope"] == "unverified_raw_diagnostic_only"
        and observation["identity_verified"] is False
        and observation["missing"] == [],
        "Invalid raw observation status",
    )
    same(
        observation["artifacts"],
        {name: raw["artifacts"][name] for name in names},
        "raw observation artifact binding",
    )
    names.add("raw-first-observation.json")
    require(
        set(raw["artifacts"]) == names
        and all(
            sha256((out / name).read_bytes()).hexdigest() == h
            for name, h in raw["artifacts"].items()
        ),
        "Unbound raw first artifacts",
    )
    return capture


def verify_interaction_target(capture, interaction):
    """An observed source/display defect is distinct from wrong target identity."""
    report = capture["report"]
    clicked = interaction.get("clicked_id")
    completed = interaction["status"] == "complete"
    if clicked is None:
        require(not completed, "No original first-screen interaction target")
        return
    require(clicked in report["first_screen"], "Wrong original first-screen interaction target")
    front = next(row for row in report["front"] if row["id"] == clicked)
    finding = next(row for row in report["findings"] if row["id"] == clicked)
    source = finding.get("checked_support") or next(
        (row for row in finding["evidence"] if front["quote"] in row["quote"]),
        finding["evidence"][0],
    )
    if "source" in interaction:
        same(
            {key: interaction["source"][key] for key in source},
            source,
            "interaction original source locator",
        )
    else:
        require(not completed, "Missing original interaction source")
    if "verdict" in interaction:
        same(interaction["verdict"]["target_id"], clicked, "interaction verdict target")
        same(interaction["verdict"]["parent_revision"], 1, "interaction parent revision")
    if completed:
        require(
            _uuid(interaction["challenge_run"])
            and interaction["challenge_run"] != report["run_id"]
            and "verdict" in interaction,
            "Wrong later interaction run",
        )
