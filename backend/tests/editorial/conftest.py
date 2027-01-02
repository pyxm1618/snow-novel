"""These tests require the project's isolated PostgreSQL database."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select

from app.db import bind_scope, sessions
from app.editorial import gateway
from app.editorial.policy import packed
from app.platform import Job


def operation(**values):
    return {"operation_id": str(uuid4()), **values}


async def finish_fixture_jobs(owner_id, book_id):
    """Cancel only the never-dispatched index work of this fixture's fresh book."""
    async with sessions().begin() as db:
        await bind_scope(db, owner_id, book_id)
        statement = (
            select(Job)
            .where(Job.owner_id == owner_id, Job.book_id == book_id, Job.kind == "memory.refresh")
            .with_for_update()
        )
        jobs = (await db.scalars(statement)).all()
        pending = [
            job
            for job in jobs
            if job.status == "pending"
            and job.attempt == 0
            and not job.external
            and job.queue_id is None
        ]
        untouched = {job.id: job.status for job in jobs if job.status in {"stale", "cancelled"}}
        assert len(jobs) == len(pending) + len(untouched), (
            "Unexpected memory dispatch from editorial fixture"
        )
        for job in pending:
            job.status = "cancelled"
            job.error = "独立审稿测试已结束，未分发本书整理任务"
        await db.flush()
        verified = await db.scalars(statement.execution_options(populate_existing=True))
        assert {job.id: job.status for job in verified} == {
            **untouched,
            **{job.id: "cancelled" for job in pending},
        }


@pytest.fixture
async def manuscript(author):
    client, book, _ = author
    assert (await client.get(book + "/jobs")).json() == []
    owner_id = UUID((await client.get("auth/me")).json()["id"])
    book_id = UUID(book.split("/")[-1])
    created = await client.post(book + "/chapters", json=operation(title="夜", catalog_version=0))
    assert created.status_code == 200
    origin = created.json()
    path = book + "/chapters/" + origin["id"]
    paragraph = {**origin["paragraphs"][0], "text": "雨还在下。钟楼没有响。"}
    saved = await client.put(
        path, json=operation(base_version=1, title="夜", paragraphs=[paragraph])
    )
    assert saved.status_code == 200
    try:
        yield client, book, saved.json()
    finally:
        await finish_fixture_jobs(owner_id, book_id)


def test_candidate():
    return {
        "kind": "keep",
        "dimension": "叙述距离",
        "effect": "雨声衬出等候",
        "condition": "若让读者留意等待",
        "alternative": "也可能只是写天气",
        "direction": "核对先后顺序",
        "cost": "压缩会削弱停顿",
        "impact": "core",
        "priority_reason": "先留住钟声缺席的反差",
        "judgment": "前后听觉反差值得保留",
        "perspective": "text",
        "extent": "local",
        "evidence": [{"ref": "p1", "quote": "雨还在下。钟楼没有响。"}],
        "counter": [],
        "premises": [
            {
                "subject": "钟楼",
                "predicate": "响",
                "object": "钟声",
                "time": "此刻",
                "channel": "objective",
                "positive": False,
                "source": 0,
            }
        ],
    }


def synthetic_field_review(item):
    """Permissive protocol control, NOT an independent semantic finding."""
    return {
        "advice_consistent": True,
        "fields": [
            {"field": field, "text": item[field], "coverage": "complete", "claims": []}
            for field in (
                "judgment",
                "effect",
                "condition",
                "alternative",
                "direction",
                "cost",
                "priority_reason",
            )
        ],
    }


def candidate_stimulus(schema, inputs, system, inject):
    """Keep the original M1 public response fixture untouched."""
    from benchmarks.review.stimuli import stimulus

    if schema == "PlacementAudit":
        return {"reviews": [{"id": row["id"], "reason_hash": row["reason_hash"],
                              "coverage": "incomplete", "verdict": "pending", "segments": []}
                             for row in inputs["placements"]]}
    reply = stimulus(schema, inputs, system, inject)
    if schema == "Checks":
        for item, check in zip(inputs["candidates"], reply["checks"], strict=True):
            check["semantic"] = synthetic_field_review(item)
    if schema == "Selection":
        # Candidate fixture uses previously independently checked content.
        entries = {item["id"]: item for item in inputs["entries"]}
        for row in reply["placements"]:
            row["reason"] = entries[row["id"]]["priority_reason"]
        # These samples predate score review. Explicitly supply the new
        # protocol's normal control per actual grade/finding pair; this is
        # an offline contract fixture, not a measured model judgment.
        reply["score_reviews"] = [
            {
                "grade_id": grade["id"],
                        "audit": {"text": grade["reason"], "score": grade["score"],
                                  "coverage": "complete", "claims": []},
                "opinion_id": item["id"],
                "verdict": "compatible",
                "reason": "受控合成答复：同一标准数值与理由一致",
            }
            for item in inputs["entries"]
            for grade in item.get("grades", [])
        ]
    return reply


class OfflineEditor:
    """Protocol-only stand-in. Never assert that an output is a genuine editorial verdict."""

    def __init__(self):
        self.calls = []
        self.conflict = False
        self.reverse = False
        self.drop_at = None
        self.malformed_at = None
        self.static_receipt = None
        self.revelation = False
        self.fail_comparison = None
        self.comparisons = 0
        self.unsafe = False
        self.ruling = "uphold"
        self.hook = None
        self.invalid_quote = False
        self.supported_criteria = set()

    def answer(self, name, payload, system):
        if name == "OmissionProposal":
            return {"route": None, "hypothesis": None, "candidate": None}
        if name in {"Read", "Impression"}:
            row = payload["core"][0]
            source = {"ref": row["ref"], "start": row["start"], "quote": row["text"][:5]}
            result = {
                "note": "雨声带出等待",
                "effects": [{"source": source, "effect": "有停顿"}],
                "seam": "检查过前文接缝",
            }
            if name == "Read":
                turns = [{"ref": "p1", "quote": "钟楼没有响。"}] if self.revelation else []
                return {
                    **result,
                    "queries": [],
                    "turns": turns,
                    "scenes": [
                        {
                            "first": row["ref"],
                            "last": payload["core"][-1]["ref"],
                            "topic": "等待",
                            "involved": [],
                            "decider": "未知",
                            "actor": "未知",
                            "cost": "未知",
                            "change": "听到雨声",
                            "opportunity": "unknown",
                        }
                    ],
                }
            return {**result, "question": "什么时候有回应"}
        if name == "AtCut":
            rows = payload.get("core") or [payload["added"]]
            row = next((item for item in rows if item["text"].strip()), rows[0])
            quote = row["text"][: min(280, len(row["text"]))]
            return {
                "known": quote, "uncertain": "结尾仍不确定",
                "sources": [{"ref": row["ref"], "quote": quote, "start": row["start"]}],
            }
        if name == "Contrast":
            return {"comparison": "等待与目标一致"}
        if name == "ProbeList":
            return {"queries": [{"terms": ["钟楼"], "question": "谁确实听到了？"}]}
        if name == "Draft":
            candidate = test_candidate()
            candidate["criterion_ids"] = [
                item["id"]
                for item in payload["task"]["standards"]
                if item["dimension"]
                in {
                    "文学完成度",
                    "作者意图达成",
                    "连载吸引力",
                    candidate["dimension"],
                    *self.supported_criteria,
                }
            ]
            if "comparison" in payload["observations"]:
                self.comparisons += 1
                if self.fail_comparison == self.comparisons:
                    return {"invalid": True}
            if len(payload["core"][0]["text"]) > 100 or payload["core"][0]["ref"] != "p1":
                row = payload["core"][0]
                candidate["evidence"] = [
                    {"ref": row["ref"], "start": row["start"], "quote": row["text"][:5]}
                ]
            if "开放审读。" in system:
                return {"candidates": [], "gaps": []}
            if self.reverse:
                candidate["kind"] = "revisit"
            if self.conflict and "商业网文编辑。" in system:
                candidate["premises"][0]["positive"] = True
            if self.unsafe:
                candidate["direction"] = "改成：“模型续写”"
            if self.invalid_quote:
                candidate["evidence"][0]["quote"] = "原文里没有这一句"
            return {
                "candidates": [candidate],
                "gaps": [],
                "inspections": [
                    {"item": name, "status": "checked", "reason": "已核对本段并保留原句"}
                    for name in payload["task"]["inspection_items"]
                ],
            }
        if name == "Checks":
            joins = []
            for edge in payload.get(
                "boundaries", payload.get("observations", {}).get("boundaries", [])
            ):
                offset = edge["offset"]
                rows = sorted(
                    [s for s in payload["core"] + payload["sources"] if s["ref"] == edge["ref"]],
                    key=lambda s: s["start"],
                )
                before = next(
                    (s["text"][-6:] for s in rows if s["start"] + len(s["text"]) == offset), ""
                )
                after = next((s["text"][:6] for s in rows if s["start"] == offset), "")
                if before and after:
                    joins.append(
                        {"ref": edge["ref"], "start": offset - len(before), "quote": before + after}
                    )
            return {
                "checks": [
                    {
                        "id": item["id"],
                        "joins": joins,
                        "checked_extent": item["extent"],
                        "semantic": synthetic_field_review(item),
                        "evidence_relevant": [True for _ in item["evidence"]],
                        "counter_relevant": [True for _ in item["counter"]],
                        "criterion_ids": item.get("criterion_ids", []),
                        "support": True,
                        "premises": [True],
                        "safe": True,
                        "right_perspective": True,
                        "goal_matched": True,
                        "reason": "已检查语境",
                        "verdict": "supported",
                    }
                    for item in payload["candidates"]
                ]
            }
        if name == "Grading":
            ids = [payload["verified"][0]["id"]]
            return {
                "nominations": ids,
                "assessments": [
                    {"dimension": dim, "finding_ids": ids, "reason": "先有雨声再听静默", "score": 7}
                    for dim in payload["dimensions"]
                ],
            }
        if name == "Selection":
            ids = [item["id"] for item in payload["entries"]]
            return {
                "first": ids[:2],
                "disputes": [],
                "placements": [{"id": item["id"], "reason": item["priority_reason"]} for item in payload["entries"]],
                "score_reviews": [
                    {
                        "grade_id": grade["id"],
                        "audit": {"text": grade["reason"], "score": grade["score"],
                                  "coverage": "complete", "claims": []},
                        "opinion_id": item["id"],
                        "verdict": "compatible",
                        "reason": "受控合成答复：同一标准数值与理由一致",
                    }
                    for item in payload["entries"]
                    for grade in item.get("grades", [])
                ],
            }
        if name == "PlacementAudit":
            # Unbound new reasons held unless a test supplies genuinely
            # explicit independent source-bound approval of its meaning.
            return {"reviews": [{"id": row["id"], "reason_hash": row["reason_hash"],
                                  "coverage": "incomplete", "verdict": "pending", "segments": []}
                                 for row in payload["placements"]]}
        if name == "Ruling":
            change = self.ruling == "modify"
            replacement = test_candidate() if change else None
            if change:
                replacement["criterion_ids"] = [item["id"] for item in payload["task"]["standards"]]
                replacement["evidence"] = [{"ref": "p1", "quote": "钟楼没有响。"}]
                replacement["judgment"] = "沉默并不说明有人离开"
            return {
                "decision": self.ruling,
                "evidence": [{"ref": "p1", "quote": "钟楼没有响。"}],
                "reason": "已重读",
                "common": "没有钟声",
                "difference": "听感解释不同",
                "affected_ids": [f["id"] for f in payload["original"]],
                "basis": "misreading" if change else "none",
                "replacement": replacement,
            }
        if name == "Grounding":
            return {
                "links": [
                    {
                        "index": q["index"],
                        "claim_id": identity,
                        "fact": 0 if payload["claims"][identity]["facts"] else None,
                        "relation": "supports",
                        "changes_premise": payload["decision"] in {"withdraw", "modify"},
                        "reason": "已逐项对照原判断和引文",
                    }
                    for q in payload["citations"]
                    for identity in q["eligible"]
                ]
            }
        if name == "Alignment":
            return {
                "finding_id": payload["finding"]["id"],
                "criterion_id": payload["criterion_id"],
                "supported": True,
                "reason": "原句的听觉效果可用于核实新目标",
            }
        if name == "Regrade":
            return {"reason": "原文含义需收窄", "score": 6}
        if name == "Deltas":
            return {
                "changes": [
                    {
                        "previous_id": before["id"],
                        "current_id": after["id"],
                        "status": "persists",
                        "reason": "仍有听觉反差",
                        "evidence": [],
                    }
                    for before, after in zip(payload["previous"], payload["current"], strict=True)
                ]
            }
        raise AssertionError(f"Unhandled response schema {name}")

    async def respond(self, request):
        assert str(request.url) == gateway.ENDPOINT
        body = json.loads(request.content)
        system = body["messages"][0]["content"]
        payload = json.loads(body["messages"][1]["content"])
        name = json.loads(system.split("\n")[-2])["title"]
        self.calls.append((name, payload, body["model"]))
        if self.drop_at == len(self.calls):
            raise httpx.ReadTimeout("offline injected timeout")
        if self.hook:
            await self.hook()
        answer = self.answer(name, payload, system)
        if name == "ProbeList" and "read_units" in payload and "queries" in answer:
            # Only the controlled fixture supplies a synthetic approval;
            # production never fabricates missing independent checks.
            from benchmarks.review.m2_read_controls import synthetic_read_checks

            if "read_checks" not in answer:
                answer["read_checks"] = synthetic_read_checks(payload)
        if name == "Checks":
            # Legacy test builders return explicit full locators and ordinal
            # occurrences. This fixture emits the current wire E names;
            # malformed/current compact responses remain unmodified.
            from app.editorial.check_identity import evidence_id
            for row in answer.get("checks", []):
                if not isinstance(row, dict) or "source_table" in row:
                    continue
                semantic = row.get("semantic")
                local = semantic.get("local_scope") if isinstance(semantic, dict) else None
                if isinstance(local, dict) and isinstance(local.get("occurrences"), list):
                    local["occurrences"] = [
                        evidence_id(row["id"], i) if type(i) is int and i >= 0 else i
                        for i in local["occurrences"]
                    ]
        if self.malformed_at == len(self.calls):
            answer = {"malformed": True}
        return httpx.Response(
            200,
            json={
                "id": self.static_receipt or str(uuid4()),
                "model": body["model"],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(answer, ensure_ascii=False),
                            "reasoning_content": "not stored",
                        },
                    }
                ],
            },
        )


@pytest.fixture
async def provider(manuscript, monkeypatch, tmp_path):
    client, path, _ = manuscript
    model = OfflineEditor()
    policy = tmp_path / "approval"
    entry = {
        "authorization_id": str(uuid4()),
        "owner_id": (await client.get("auth/me")).json()["id"],
        "book_id": path.split("/")[-1],
        "purposes": ["review", "reader", "verify"],
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        "agreement_ref": "offline-integration-only",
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
                "alias": alias,
                "tokenizer_bound_checked": True,
                "input_cny_per_million": 1,
                "output_cny_per_million": 4,
                "context_tokens": 65536,
                "output_tokens": 4096,
            }
            for alias in ["deepseek-flash", "deepseek-v4-pro"]
        ],
    }
    policy.write_bytes(packed({"permits": [entry]}))
    monkeypatch.setenv("SNOW_MODEL_POLICY_FILE", str(policy))
    monkeypatch.setattr(gateway, "api_key", lambda: uuid4().hex)
    transport = httpx.MockTransport(model.respond)
    monkeypatch.setattr(
        gateway,
        "httpx",
        SimpleNamespace(
            HTTPError=httpx.HTTPError,
            Timeout=httpx.Timeout,
            AsyncClient=lambda **kw: httpx.AsyncClient(transport=transport, **kw),
        ),
    )
    return model
