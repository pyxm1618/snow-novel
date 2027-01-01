"""Real editor and queue; only the model transport is an offline, fixed public fixture."""

import asyncio
import contextlib
import json
import os
import shutil
import socket
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import psycopg
import uvicorn
from psycopg.conninfo import conninfo_to_dict

from app.editorial import gateway
from app.editorial.policy import digest
from benchmarks.review import blind
from benchmarks.review.m1_route_paint import verify_paint_artifacts
from benchmarks.review.stimuli import BAR, GOALS, SOUND, direct, stimulus
from benchmarks.review.trace import audit_front, blind_reads, exchanges

HERE = Path(__file__).parent
ROOT = HERE.parents[2]
ROUTES = ["literary", "commercial", "free"]
FIRST_ARTIFACTS = (
    "capture.json",
    "api-first.json",
    "viewport.json",
    "first-screen.png",
    "first-binding.json",
    "first-summary.json",
)


def save(where, value):
    with where.open("x", encoding="utf-8") as target:
        json.dump(value, target, ensure_ascii=False, indent=2)


def check_isolation():
    pg = Path(os.environ["PGHOST"])
    assert os.environ["SNOW_TEST_DATABASE"] == "1" and pg.parent == Path("/tmp")
    assert pg.name.startswith("snow-ci.") and not os.environ.get("SNOW_MODEL_KEY_FILE")
    for name in ("DATABASE_URL", "QUEUE_URL"):
        u = conninfo_to_dict(os.environ[name])
        assert u["host"] == str(pg) and u.get("dbname") == "snow" and not u.get("hostaddr")
    assert not os.environ.get("SNOW_MODEL_POLICY_FILE")


def configure_site(folder):
    # Copy this checkout's web source, not compiled assets from another build.
    site = folder / "site"
    shutil.copytree(
        ROOT / "web",
        site,
        ignore=shutil.ignore_patterns(
            "node_modules",
            "dist",
            "test-results",
            ".vite",
            "playwright-report",
        ),
    )
    fault = os.environ.get("SNOW_M1_BROWSER_FAULT")
    if fault:
        # Modify only the temporary copied UI, never the tracked source nor
        # the model/API evidence. The browser must render the altered UI.
        src = site / "src/Report.tsx"
        original = src.read_text()
        controls = {
            "reverse-kind": (
                "? kinds[item.kind]",
                '? (item.route === "literary" && item.kind === "keep" ? "建议重看" : kinds[item.kind])',
            ),
            "transparent-judgment": (
                "<h4>{text.judgment}</h4>",
                '<h4 style={item.route === "literary" ? {opacity: 0} : undefined}>{text.judgment}</h4>',
            ),
            "reverse-judgment": (
                "<h4>{text.judgment}</h4>",
                '<h4>{item.route === "literary" ? "删除抽回半寸的动作" : text.judgment}</h4>',
            ),
        }
        before, after = controls[fault]
        assert original.count(before) == 1
        changed = original.replace(before, after, 1)
        src.write_text(changed)
        save(
            folder / "browser-control.json",
            {
                "fault": fault,
                "scope": "temporary frontend copy only",
                "original_report_tsx_sha256": sha256(original.encode()).hexdigest(),
                "temporary_report_tsx_sha256": sha256(changed.encode()).hexdigest(),
            },
        )
    modules = Path(os.environ["SNOW_M1_WEB_MODULES"]).resolve()
    assert (modules.parent / "package-lock.json").read_bytes() == (
        site / "package-lock.json"
    ).read_bytes()
    (site / "node_modules").mkdir()
    # Don't allow Vite to write its optimizer caches to another worktree.
    for package in modules.iterdir():
        if package.name in {".bin"} or not package.name.startswith("."):
            (site / "node_modules" / package.name).symlink_to(package, target_is_directory=True)
    return site


def synthetic_permit(identity):
    return {
        "authorization_id": str(uuid4()),
        "owner_id": str(UUID(identity["owner_id"])),
        "book_id": str(UUID(identity["book_id"])),
        "purposes": ["review"],
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        "agreement_ref": "offline-public-synthetic-test-only",
        "manuscript_authorized": True,
        "domestic_processing_verified": True,
        "retention_verified": True,
        "no_training_verified": True,
        "access_controls_verified": True,
        "deletion_verified": True,
        "max_cny": "1",
        "max_tokens": 500000,
        "endpoint": gateway.ENDPOINT,
        "models": [
            {
                "alias": "deepseek-flash",
                "tokenizer_bound_checked": True,
                "input_cny_per_million": 1,
                "output_cny_per_million": 4,
                "context_tokens": 65536,
                "output_tokens": 4096,
            }
        ],
    }


def offline_gateway(monkeypatch, wire):
    async def respond(request):
        # MockTransport never opens a socket, even if the product changes its endpoint.
        assert str(request.url) == gateway.ENDPOINT
        raw = request.content.decode()
        body = json.loads(raw)
        system = body["messages"][0]["content"]
        schema = json.loads(system.split("\n")[-2])["title"]
        inputs = json.loads(body["messages"][1]["content"])
        answer = stimulus(schema, inputs, system, False)
        if schema == "Draft" and os.environ.get("SNOW_M1_OMIT_INSPECTIONS") != "1":
            # The public stimulus predates chapter-level inspections. In the normal
            # control the offline responder returns explicit, scoped observations;
            # the partial control runs that original responder unchanged.
            checks = {
                "专名": "两段唯一具名人物为阿梨",
                "标点": "核对两段短句的逗号和句号",
                "重复与错漏字": "核对两段动作和咳声的用字",
                "人物动机": "所读动作是落闩后抽回",
                "时间与物件": "首段写冬至和门闩",
                "规则": "两段未陈述需要跨章核查的规则",
                "伏笔与故事线": "咳声出现时未交代来人身份",
            }
            answer["inspections"] = [
                {"item": k, "status": "checked", "reason": checks[k]}
                for k in inputs["task"]["inspection_items"]
            ]
        reply = {
            "id": str(uuid4()),
            "model": body["model"],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(answer, ensure_ascii=False),
                    },
                }
            ],
        }
        wire.append({"request": raw, "reply": reply})
        return httpx.Response(200, json=reply)

    monkeypatch.setattr(
        gateway,
        "httpx",
        SimpleNamespace(
            HTTPError=httpx.HTTPError,
            Timeout=httpx.Timeout,
            AsyncClient=lambda **kw: httpx.AsyncClient(
                transport=httpx.MockTransport(respond), **kw
            ),
        ),
    )
    monkeypatch.setattr(gateway, "api_key", lambda: "offline-placeholder-not-a-key")


async def pump():
    from app import queue as svc
    from app.access import verify_queue_role

    async with svc.queue.open_async():
        async with await psycopg.AsyncConnection.connect(svc.QUEUE_URL) as conn:
            await verify_queue_role(conn)
        while True:
            async with await psycopg.AsyncConnection.connect(svc.QUEUE_URL) as conn:
                n = await svc.dispatch(conn)
            if n:
                await svc.queue.run_worker_async(
                    queues=["interactive", "batch"],
                    wait=False,
                    listen_notify=False,
                    install_signal_handlers=False,
                )
            else:
                await asyncio.sleep(0.1)


def observe_view(report, screen):
    """A faithful sample can contain a product failure; distinguish it from no measurement."""
    cards = screen["cards"]
    api_ids = report["first_screen"]
    ids = [c["id"] for c in cards]
    # Identity ambiguity isn't a reliable observation.
    assert all(isinstance(i, str) and i for i in ids)
    assert len(set(ids)) == len(ids)
    assert isinstance(screen["ui_received_same_first_report"], bool)
    assert screen["ui_received_same_first_report"]
    rows = []

    def row(identity, field, expected, observed, status):
        rows.append(
            {
                "id": identity,
                "field": field,
                "expected": expected,
                "observed": observed,
                "status": status,
            }
        )

    if ids != api_ids:
        row(None, "primary_ids", api_ids, ids, "mismatch")
    front = {r["id"]: r for r in report["front"]}
    findings = {f["id"]: f for f in report["findings"]}
    for card in cards:
        identity = card["id"]
        if identity not in front:
            continue
        finding = findings[identity]
        expected = {
            key: front[identity][key]
            for key in ("judgment", "effect", "condition", "priority_reason", "cost")
        }
        expected["kind"] = finding["kind"]
        source = finding.get("checked_support") or finding["evidence"][0]
        expected["quote"] = (
            source["quote"][:42] + "…"
            if finding.get("checked_support") and len(source["quote"]) > 42
            else front[identity]["quote"]
        )
        visible = card["visible_fields"]
        for key, value in expected.items():
            observed = card.get(key)
            if key not in visible:
                row(identity, key, value, observed, "not_visible")
            elif not isinstance(observed, str):
                row(identity, key, value, observed, "unavailable")
            elif observed != value:
                row(identity, key, value, observed, "mismatch")
        # CSS is corroboration, never a semantic judgment; some lawful kinds
        # (e.g. proofread) also use revisit styling. Record conflict separately.
        if card["kind"] in ("keep", "revisit") and card["css_kind"] != card["kind"]:
            row(identity, "css_kind", card["kind"], card["css_kind"], "mismatch")
    return rows


def seal_first(out, wire, plan, control):
    """Check the first browser/API/receipt binding before allowing any follow-up."""
    api = blind.read(out / "api-first.json")
    report, trace, chapter = api["report"], api["trace"], api["chapter"]
    ids = {c["provider_id"] for c in trace["calls"]}
    first = [w for w in wire if w["reply"]["id"] in ids]
    assert len(first) == len(wire), "A later call started before the first seal"
    capture = {**api, "wire": first}
    seen = exchanges(report, trace, first)
    hashes = blind_reads(chapter, report, trace, first, [], ROUTES)
    count = audit_front(
        chapter, report, trace, first, {("literary", 1): "kept", ("commercial", 1): "kept"}
    )
    assert [p["text"] for p in chapter["paragraphs"]] == plan.visible
    assert report["settings"]["goal"] == plan.goal
    partial = os.environ.get("SNOW_M1_OMIT_INSPECTIONS") == "1"
    assert report["report_revision"] == 1 and report["status"] == (
        "partial" if partial else "complete"
    )
    if partial:
        assert report["gaps"] and all("本片没有提交核查结果" in x for x in report["gaps"])
    else:
        # Reuse the existing one-report anonymization and strict wire replay.
        # Never call the two-build assignment helper on one build.
        plan.chapter_version = chapter["version"]
        text = blind.product_text(plan, capture)
        save(
            out / "anonymous-single.json",
            {
                "status": "offline_single_report_no_panel",
                "text": text,
                "human_reviews": 0,
                "scope": "formatted report, not actual viewport",
            },
        )

    # C must not silently become a lookup-augmented run on the B label:
    # one book/one chapter, trace and every supplied text checked against exactly these paragraphs.
    assert not any(report["chapter_id"] != p["chapter_id"] for p in trace["target"])
    screen = blind.read(out / "viewport.json")
    assert (screen["run_id"], screen["report_revision"]) == (report["run_id"], 1)
    assert screen["scroll_y"] == screen["panel_scroll"] == 0
    optical = verify_paint_artifacts(out, screen)
    observations = observe_view(report, screen)
    assert screen.get("browser_fault") == (control and control["fault"])
    binding = blind.read(out / "first-binding.json")
    assert binding == {
        "run_id": report["run_id"],
        "report_revision": 1,
        "chapter_id": chapter["id"],
        "chapter_version": chapter["version"],
        "save_http": 200,
        "original_reads_equal": True,
        "interaction_control": os.environ.get("SNOW_M1_INTERACTION_CONTROL"),
    }
    with (out / "first-screen.png").open("rb") as png:
        assert png.read(8) == b"\x89PNG\r\n\x1a\n"
    assert (out / "first-screen.png").stat().st_size > 64
    # Only a checked, independently readable first report can authorize the
    # later browser action. Never overwrite this original capture.
    save(out / "capture.json", capture)
    summary = {
        "scope": "one build, public synthetic two-paragraph chapter, no human/paid model",
        "chapter_hash": plan.edition_sha256,
        "A": "independent fixed direct-read fixture",
        "B": {
            "report_id": report["run_id"],
            "receipt_count": len(seen),
            "published": count,
            "read_receipt_hashes": hashes,
            "status": report["status"],
        },
        "C": {
            "status": "not_applicable",
            "reason": "one chapter only; all supplied core/sources/carry match target; no expanded source",
        },
        "D": {
            "source": "B; same report and revision before challenge",
            "new_model_calls": 0,
            "browser_fault": control and control["fault"],
            "observations": observations,
            "optical": optical,
            "interaction_status": "pending",
            "interaction_control": binding["interaction_control"],
            "evidence": ["viewport.json", "first-screen.png", "first-binding.json"],
        },
        "paid_model_calls": 0,
        "actual_provider_revision": None,
        "paid_cny": 0,
        "author": "Playwright automation; not human evaluation",
        "product_replay": "not_applicable: partial input"
        if partial
        else "existing blind.product_text (including verify_product) passed",
    }
    save(out / "first-summary.json", summary)
    save(
        out / "first-seal.json",
        {
            **binding,
            "artifacts": {
                name: sha256((out / name).read_bytes()).hexdigest() for name in FIRST_ARTIFACTS
            },
        },
    )
    return summary


def finalize_interaction(out, summary, browser_rc):
    """Keep first-stage evidence even when a later browser operation fails."""
    binding = blind.read(out / "first-binding.json")
    seal = blind.read(out / "first-seal.json")
    assert all(seal[k] == v for k, v in binding.items())
    assert set(seal["artifacts"]) == set(FIRST_ARTIFACTS)
    assert all(
        sha256((out / name).read_bytes()).hexdigest() == value
        for name, value in seal["artifacts"].items()
    )
    assert summary == blind.read(out / "first-summary.json")
    if "optical" in summary["D"]:
        assert (
            verify_paint_artifacts(out, blind.read(out / "viewport.json"))
            == summary["D"]["optical"]
        )
    path = out / "interaction.json"
    if not path.exists():
        assert browser_rc != 0, "Browser returned success without an interaction record"
        save(
            path,
            {
                "status": "failed",
                "stage": "after_first_seal",
                "reason": "Browser exited without recording the later interaction",
                "first_run": binding["run_id"],
                "source_run_revision": 1,
                "save_http": 200,
                "saved_version": binding["chapter_version"],
                "original_reads_equal": True,
            },
        )
    check = blind.read(path)
    assert (
        check["original_reads_equal"] is True
        and check["first_run"] == binding["run_id"]
        and check["source_run_revision"] == 1
        and check["saved_version"] == binding["chapter_version"]
        and check["save_http"] == 200
    )
    status = check["status"]
    if status == "complete":
        assert browser_rc == 0 and check["stage"] == "completed"
        assert check["verdict"]["target_id"] == check["clicked_id"]
        assert check["original_front_and_scores_intact"] and check["history_count"] == 2
        if not check.get("marked_matches_quote"):
            summary["D"]["observations"].append(
                {
                    "id": check["clicked_id"],
                    "field": "source_mark",
                    "expected": check["source"]["quote"],
                    "observed": check["source"]["marked"],
                    "status": "mismatch",
                }
            )
    else:
        assert status in ("unavailable", "failed") and check["reason"] and check["stage"]
        assert (browser_rc == 0) == (status == "unavailable")
    summary["D"]["interaction_status"] = status
    summary["D"]["interaction_stage"] = check["stage"]
    summary["D"]["evidence"].append("interaction.json")
    save(out / "route-summary.json", summary)
    return status


async def test_m1_public_author_route(tmp_path, monkeypatch):
    check_isolation()
    out = Path(os.environ["SNOW_M1_ROUTE_OUT"])
    assert not any(out.iterdir()) and not out.resolve().is_relative_to(ROOT.resolve())
    site = configure_site(tmp_path)
    control = (
        blind.read(tmp_path / "browser-control.json")
        if (tmp_path / "browser-control.json").is_file()
        else None
    )
    if control:
        save(out / "browser-control.json", control)
    wire = []
    offline_gateway(monkeypatch, wire)
    permit = tmp_path / "permit"
    monkeypatch.setenv("SNOW_MODEL_POLICY_FILE", str(permit))
    from app.main import app

    plan = SimpleNamespace(
        model="deepseek-flash",
        goal=GOALS[0],
        visible=[BAR, SOUND],
        edition_sha256=digest([BAR, SOUND]),
        thinking=True,
        max_tokens=200000,
        input_cny_per_million="1",
        output_cny_per_million="4",
    )
    a = direct(plan, {"plan": digest(["single-build-offline", plan.goal, plan.visible])})
    # Direct fixture's synthetic cost/timing counters are not actual provider billing.
    save(out / "direct.json", a)
    save(
        tmp_path / "source.json",
        {
            "visible": plan.visible,
            "goal": plan.goal,
            "interaction_control": os.environ.get("SNOW_M1_INTERACTION_CONTROL"),
        },
    )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.listen()
    server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
    serving = asyncio.create_task(server.serve(sockets=[sock]))
    jobs = asyncio.create_task(pump())
    browser = None
    summary = None
    try:
        for _ in range(200):
            if server.started:
                break
            if serving.done():
                await serving
            await asyncio.sleep(0.05)
        assert server.started
        # Node receives no connection strings, secret paths, session tokens or model config.
        node_env = {
            k: os.environ[k]
            for k in ("HOME", "PATH", "TMPDIR", "LANG", "PW_CHANNEL", "PLAYWRIGHT_BROWSERS_PATH")
            if k in os.environ
        }
        node_env["SNOW_API_ORIGIN"] = f"http://127.0.0.1:{port}"
        browser = await asyncio.create_subprocess_exec(
            "node",
            str(HERE / "m1_route_browser.cjs"),
            str(site),
            str(tmp_path),
            str(out),
            env=node_env,
        )
        async with asyncio.timeout(180):
            while browser.returncode is None:
                if jobs.done():
                    await jobs
                if (tmp_path / "identity.json").exists() and not permit.exists():
                    ident = json.loads((tmp_path / "identity.json").read_text())
                    save(tmp_path / "permit.tmp", {"permits": [synthetic_permit(ident)]})
                    (tmp_path / "permit.tmp").rename(permit)
                if summary is None and (tmp_path / "first-ready").exists():
                    summary = seal_first(out, wire, plan, control)
                    save(tmp_path / "first-ack.tmp", {"run_id": summary["B"]["report_id"]})
                    (tmp_path / "first-ack.tmp").rename(tmp_path / "first-ack.json")
                await asyncio.sleep(0.1)
    finally:
        if browser and browser.returncode is None:
            browser.terminate()
            await browser.wait()
        jobs.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await jobs
        server.should_exit = True
        await serving
        sock.close()
        # Persist only model payload and visible answers, never HTTP headers or hidden reasoning.
        save(out / "wire.json", wire)
        if summary is not None:
            assert browser is not None and browser.returncode is not None
            finalize_interaction(out, summary, browser.returncode)

    assert summary is not None, "No first report passed the seal"
    assert browser.returncode == 0, "Author route stopped after first seal; see interaction.json"
