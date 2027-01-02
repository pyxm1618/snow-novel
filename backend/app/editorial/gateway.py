"""A stateless JSON-only DeepSeek transport with durable, book-scoped reservations.

No model is given a database handle or retrieval tools. Only the answer, never the
provider's reasoning field or request headers, can become a step checkpoint.
"""

import base64
import json
import re
import time
from decimal import Decimal
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, Field, ValidationError

from .intake import same_json
from .policy import (
    ENDPOINT,
    REVIEW_TEMPLATE,
    TEMPLATE,
    ModelBlocked,
    ModelFailure,
    Rate,
    ReturnedAnswerRejected,
    api_key,
    authorize,
    check_sources,
    digest,
    packed,
    settings_ref,
)
from .store import append, latest, now


class Usage(BaseModel):
    prompt_tokens: int = Field(strict=True, gt=0)
    completion_tokens: int = Field(strict=True, ge=0)
    total_tokens: int = Field(strict=True, gt=0)
    prompt_cache_hit_tokens: int | None = Field(default=None, strict=True, ge=0)
    prompt_cache_miss_tokens: int | None = Field(default=None, strict=True, ge=0)
    completion_tokens_details: dict | None = None


class Response(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,180}$")
    model: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    model_version: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    choices: list[dict]
    usage: Usage


class UnknownUsage(Exception):
    """There is no reliable receipt. Do not free the reservation or retry."""


def serialize(rate: Rate, system: str, payload: dict) -> bytes:
    body = {
        "model": rate.alias,
        "messages": [
            {"role": "system", "content": system + "\n只返回一个 JSON 对象。"},
            {"role": "user", "content": packed(payload).decode()},
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": rate.output_tokens,
        "stream": False,
        "thinking": {"type": "enabled" if rate.thinking else "disabled"},
    }
    if rate.thinking:
        body["reasoning_effort"] = "high"
    else:
        body["temperature"] = 0
    raw = packed(body)
    if len(raw) > rate.input_limit:
        raise ModelBlocked("请求超过已核实的模型窗口，未截断或发送")
    if json.loads(json.loads(raw)["messages"][1]["content"]) != payload:
        raise ModelFailure("实发内容与已核清单不符")
    return raw


def strict_object(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError("duplicate key")
        obj[k] = v
    return obj


def minimum_prompt_tokens(raw: bytes, rate: Rate):
    content_size = sum(len(m["content"].encode()) for m in json.loads(raw)["messages"])
    return max(2, (content_size + rate.max_bytes_per_token - 1) // rate.max_bytes_per_token)


def parse_receipt(raw: bytes, rate: Rate, reserved: int, minimum: int = 2, *, capture=None):
    try:
        receipt = Response.model_validate(json.loads(raw, object_pairs_hook=strict_object))
    except ValueError, ValidationError, RecursionError:
        raise UnknownUsage from None
    u = receipt.usage
    if (
        u.prompt_tokens + u.completion_tokens != u.total_tokens
        or not minimum <= u.prompt_tokens <= reserved
        or u.completion_tokens > rate.output_tokens
        or (u.prompt_cache_hit_tokens or 0) > u.prompt_tokens
        or receipt.model != rate.alias
    ):
        raise UnknownUsage
    choice = receipt.choices[0] if len(receipt.choices) == 1 else {}
    msg = choice.get("message")
    content = (
        msg.get("content") if isinstance(msg, dict) and msg.get("role") == "assistant" else None
    )
    hit, miss = u.prompt_cache_hit_tokens, u.prompt_cache_miss_tokens
    reasoning = (u.completion_tokens_details or {}).get("reasoning_tokens")
    if (
        (miss is not None and miss > u.prompt_tokens)
        or (hit is not None and miss is not None and hit + miss != u.prompt_tokens)
        or (
            reasoning is not None
            and (type(reasoning) is not int or not 0 <= reasoning <= u.completion_tokens)
        )
        or (content and u.completion_tokens <= (reasoning or 0))
    ):
        raise UnknownUsage
    stop = choice.get("finish_reason")
    answer = None
    if stop == "stop" and isinstance(content, str):
        try:
            obj = json.loads(content, object_pairs_hook=strict_object)
            if isinstance(obj, dict) and obj and b"\\u0000" not in packed(obj):
                answer = obj
        except ValueError, RecursionError:
            answer = None
    answer_hash = None
    if isinstance(content, str):
        try:
            content_bytes = content.encode("utf-8")
            answer_hash = digest(content)
        except UnicodeError:
            answer = None
        else:
            if capture is not None:
                capture.update(
                    content_b64=base64.b64encode(content_bytes).decode("ascii"),
                    wire_sha256=digest(content_bytes),
                    answer_hash=answer_hash,
                )
    meta = {
        "provider_id": receipt.id,
        "model": receipt.model,
        "model_revision": receipt.model_version,
        "input_tokens": u.prompt_tokens,
        "output_tokens": u.completion_tokens,
        "cache_hit_tokens": hit,
        "cache_miss_tokens": miss,
        "reasoning_tokens": reasoning if type(reasoning) is int and reasoning >= 0 else None,
        "stop": stop if stop in {"stop", "length", "content_filter", "tool_calls"} else "unknown",
        "answer_hash": answer_hash,
        "cost_upper_cny": str(rate.price(u.prompt_tokens, u.completion_tokens)),
        "status": "received" if answer else "invalid",
    }
    return meta, answer


async def send(raw: bytes, key: str, rate: Rate, *, capture=None):
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(180, connect=10),
            trust_env=False,
            follow_redirects=False,
        ) as client:
            response = await client.post(
                ENDPOINT,
                content=raw,
                headers={
                    "Authorization": "Bearer " + key,
                    "Content-Type": "application/json",
                },
            )
    except httpx.HTTPError:
        raise UnknownUsage from None
    if response.status_code != 200:
        raise UnknownUsage
    return parse_receipt(
        response.content, rate, len(raw) + 1024, minimum_prompt_tokens(raw, rate), capture=capture
    )


async def charge(ctx, scope_id, key, tokens, amount, token_limit, money_limit=None):
    last = await latest(ctx, scope_id, "spend", key)
    previous = last.payload if last else {"tokens": 0, "cny": "0"}
    count = previous["tokens"] + tokens
    total = Decimal(previous["cny"]) + amount
    if count > token_limit or (money_limit is not None and total > money_limit):
        raise ModelBlocked("剩余额度不足以覆盖本次输入与预留输出，已保留进度")
    await append(
        ctx,
        scope_id,
        "spend",
        {"tokens": count, "cny": str(total)},
        key,
        last.rev + 1 if last else 1,
    )


async def account(ctx, run_id, permit, max_tokens, tokens, cost):
    await charge(ctx, run_id, "run", tokens, cost, max_tokens)
    await charge(
        ctx,
        permit.authorization_id,
        "permit",
        tokens,
        cost,
        permit.max_tokens,
        permit.max_cny,
    )


def restore_original(saved, receipt, cached):
    """Resume from the private original JSON bytes, never normalized content."""
    try:
        raw = base64.b64decode(saved["content_b64"], validate=True)
        content = raw.decode("utf-8")
        if (
            digest(raw) != saved["wire_sha256"] or saved["wire_sha256"] != receipt["raw_wire_sha256"]
            or digest(content) != saved["answer_hash"] or saved["answer_hash"] != receipt["answer_hash"]
        ):
            raise ValueError("receipt mismatch")
        answer = json.loads(content, object_pairs_hook=strict_object)
        if not isinstance(answer, dict) or not answer or not same_json(answer, cached):
            raise ValueError("stored answer differs")
        return answer
    except (KeyError, TypeError, ValueError, UnicodeError, RecursionError):
        raise ModelFailure("原始答卷回执与私有副本不一致，禁止自动重发") from None


async def ask(
    job,
    *,
    run_id: UUID,
    key: str,
    purpose: str,
    system: str,
    payload: dict,
    max_tokens: int,
    allow_model: bool,
    allow_pro: bool = False,
    route: str = "memory",
    stage: str = "extract",
    policy_ref: str | None = None,
    response_schema: type[BaseModel] | None = None,
) -> dict:
    """A stable step key resumes this run only. Independent repeats use new run IDs."""
    from app.platform import ExternalUncertain

    if (
        not re.fullmatch(r"[A-Za-z0-9:_.-]{1,120}", key)
        or type(max_tokens) is not int
        or max_tokens <= 0
        or not isinstance(run_id, UUID)
    ):
        raise ModelFailure("无效的运行标识、调用键或预算")
    editorial = purpose in {"review", "verify", "reader"}
    permit, rate = authorize(job.owner_id, job.book_id, purpose, allow_model, allow_pro)
    pinned = settings_ref(permit, rate)
    if policy_ref is not None and policy_ref != pinned:
        raise ModelBlocked("模型配置或授权已变更，请另建审阅")
    raw = serialize(rate, system, payload)
    token_cap = len(raw) + 1024 + rate.output_tokens
    cost_cap = rate.price(len(raw) + 1024, rate.output_tokens)
    entry = {
        "id": str(uuid4()),
        "stage": stage,
        "route": route,
        "key": key,
        "purpose": purpose,
        "input_hash": digest(raw),
        "model": rate.alias,
        "settings": pinned,
        "template": REVIEW_TEMPLATE if purpose in {"verify", "review", "reader"} else TEMPLATE,
        "attempt": job.attempt,
        "started_at": now(),
        "status": "reserved",
        "input_tokens": None,
        "output_tokens": None,
        "input_upper": len(raw) + 1024,
        "input_lower": minimum_prompt_tokens(raw, rate),
        "output_upper": rate.output_tokens,
        "reserved_cny": str(cost_cap),
    }
    async with job.context(publish=True) as ctx:
        state = await latest(ctx, run_id, "state")
        if state and (
            state.payload["status"] != "running" or state.payload["job_id"] != str(job.id)
        ):
            raise ModelBlocked("审阅已取消或执行代次已变化")
        if state:
            check_sources(ctx.owner_id, ctx.book_id, state.payload.get("source_permissions", []))
        if await latest(ctx, run_id, "model_drift"):
            raise ModelBlocked("运行中模型修订号已变化，不能混合使用，请另建审阅")
        old = await latest(ctx, run_id, "call", key)
        if old:
            if (
                old.payload["settings"] != pinned
                or old.payload["input_hash"] != entry["input_hash"]
            ):
                raise ModelFailure("相同调用键的输入已变化")
            if old.payload["status"] == "reserved":
                raise ExternalUncertain("上次调用费用待核")
            cached = await latest(ctx, run_id, "answer", key)
            if cached and old.payload["status"] == "received":
                if editorial:
                    original = await latest(ctx, run_id, "answer_wire", key)
                    if not original:
                        raise ModelFailure("原始答卷私有回执缺失，禁止自动重发")
                    return restore_original(original.payload, old.payload, cached.payload)
                return cached.payload
            if old.payload["status"] == "invalid" and old.payload.get("provider_id"):
                raise ReturnedAnswerRejected(old.payload, "invalid_return", "已收到的答卷无效，禁止自动重发")
            raise ModelFailure("已收到的答卷无效，禁止自动重发")
        await account(ctx, run_id, permit, max_tokens, token_cap, cost_cap)
        await append(ctx, run_id, "call", entry, key)
        # Recheck the operator's grant after waiting for both locks. Preallocation,
        # the request identity and external-call fence commit or roll back together.
        current, selected = authorize(ctx.owner_id, ctx.book_id, purpose, allow_model, allow_pro)
        if settings_ref(current, selected) != pinned:
            raise ModelBlocked("等待期间许可已变化，请重新核实")
        secret = api_key()
        await job.mark_external(ctx)
    started = time.monotonic()
    original = {} if editorial else None
    try:
        meta, answer = await send(raw, secret, rate, capture=original)
    except UnknownUsage:
        raise ExternalUncertain("未收到可核对的用量回执，禁止自动重发") from None
    if answer is not None and response_schema is not None:
        try:
            validated = response_schema.model_validate(answer)
            # Editorial receipt stores the actual parsed JSON; validation
            # and typed projections are separate from original evidence.
            if not editorial:
                answer = validated.model_dump(mode="json")
        except ValidationError:
            meta["candidate_count"] = (
                len(answer["candidates"]) if isinstance(answer.get("candidates"), list) else None
            )
            meta["status"] = "invalid"
            answer = None
    final = {
        **entry,
        **meta,
        "elapsed_ms": round((time.monotonic() - started) * 1000),
        "finished_at": now(),
    }
    if original:
        final["raw_wire_sha256"] = original["wire_sha256"]
    actual = meta["input_tokens"] + meta["output_tokens"]
    async with job.context(publish=True, check_versions=False) as ctx:
        identity = digest(meta["provider_id"])
        if await latest(ctx, ctx.book_id, "provider", identity):
            raise ExternalUncertain("服务商回执编号被重复使用，待核实费用")
        await append(ctx, ctx.book_id, "provider", {"run_id": str(run_id), "key": key}, identity)
        await account(
            ctx,
            run_id,
            permit,
            max_tokens,
            actual - token_cap,
            Decimal(meta["cost_upper_cny"]) - cost_cap,
        )
        revision = meta["model_revision"]
        pinned_revision = await latest(ctx, run_id, "model_revision")
        if revision and not pinned_revision:
            await append(ctx, run_id, "model_revision", {"value": revision, "receipt": entry["id"]})
        elif revision and revision != pinned_revision.payload["value"]:
            final["status"] = "revision_changed"
            answer = None
            await append(
                ctx,
                run_id,
                "model_drift",
                {
                    "original": pinned_revision.payload["value"],
                    "new": revision,
                    "receipt": entry["id"],
                },
            )
        await append(ctx, run_id, "call", final, key, 2)
        if original:
            await append(ctx, run_id, "answer_wire", original, key)
        if answer:
            await append(ctx, run_id, "answer", answer, key)
        elif stage in {"draft", "cross_draft"}:
            await append(
                ctx,
                run_id,
                "decision",
                {
                    "id": key,
                    "status": "failed",
                    "target_id": None,
                    "candidate_count": meta.get("candidate_count"),
                    "reason": "未取得有效候选清单",
                },
                key,
            )
        await job.clear_external(ctx)
    if final["status"] == "revision_changed":
        raise ModelBlocked("已按回执记账，运行中模型修订号变化，须另建审阅")
    if not answer:
        raise ReturnedAnswerRejected(final, "invalid_return", "模型输出中断、重复字段或 JSON 结构无效，未计入覆盖")
    return answer
