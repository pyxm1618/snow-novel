"""Real editor and queue; only the model transport is an offline, fixed public fixture."""

import asyncio
import contextlib
import json
import os
import shutil
import socket
from datetime import UTC, datetime, timedelta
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
from benchmarks.review.stimuli import BAR, GOALS, SOUND, direct, stimulus
from benchmarks.review.trace import audit_front, blind_reads, exchanges

HERE = Path(__file__).parent
ROOT = HERE.parents[2]
ROUTES = ["literary", "commercial", "free"]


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


async def test_m1_public_author_route(tmp_path, monkeypatch):
    check_isolation()
    out = Path(os.environ["SNOW_M1_ROUTE_OUT"])
    assert not any(out.iterdir()) and not out.resolve().is_relative_to(ROOT.resolve())
    site = configure_site(tmp_path)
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
    save(tmp_path / "source.json", {"visible": plan.visible, "goal": plan.goal})
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.listen()
    server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
    serving = asyncio.create_task(server.serve(sockets=[sock]))
    jobs = asyncio.create_task(pump())
    browser = None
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
                await asyncio.sleep(0.1)
        assert browser.returncode == 0, "Author route stopped; retained partial observations"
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

    api = blind.read(out / "api-first.json")
    report, trace, chapter = api["report"], api["trace"], api["chapter"]
    ids = {c["provider_id"] for c in trace["calls"]}
    first = [w for w in wire if w["reply"]["id"] in ids]
    capture = {**api, "wire": first}
    save(out / "capture.json", capture)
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
    assert [c["id"] for c in screen["cards"]] == report["first_screen"]
    for card, front in zip(screen["cards"], report["front"], strict=True):
        keys = ["judgment", "effect", "condition", "priority_reason", "cost", "kind", "quote"]
        assert set(card["visible_fields"]) == set(keys)
        finding = next(i for i in report["findings"] if i["id"] == card["id"])
        assert card["kind"] == finding["kind"]
        for key in keys:
            if key not in ("kind", "quote"):
                assert card[key] == front[key], f"Default viewport {key} mismatch"
        assert card["quote"] == (finding.get("checked_support") or finding["evidence"][0])["quote"]
    assert screen["ui_received_same_first_report"]
    check = blind.read(out / "interaction.json")
    assert check["original_reads_equal"] and check["verdict"]["target_id"] == check["clicked_id"]
    assert check["verdict"]["decision"] == "unknown" and check["original_front_and_scores_intact"]
    save(
        out / "route-summary.json",
        {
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
                "evidence": ["viewport.json", "first-screen.png", "interaction.json"],
            },
            "paid_model_calls": 0,
            "actual_provider_revision": None,
            "paid_cny": 0,
            "author": "Playwright automation; not human evaluation",
            "product_replay": "not_applicable: partial input"
            if partial
            else "existing blind.product_text (including verify_product) passed",
        },
    )
