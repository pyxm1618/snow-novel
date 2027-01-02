"""Server-only endpoint policy. Absent or ambiguous approvals never permit a request."""

import hashlib
import json
import os
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, ValidationError

from .contracts import Contract

ENDPOINT = "https://api.deepseek.com/chat/completions"
TEMPLATE = "editorial-2"
REVIEW_TEMPLATE = "editorial-31"
ONCE_STAGES = {"first_revision_check", "first_revision_diff", "omission", "omission_check", "omission_dedup",
               "omission_cut_check", "omission_earlier", "omission_opportunity"}


def once_step(step):
    return bool(step and len(step.split(".")) >= 2 and step.split(".")[1] in ONCE_STAGES)

Money = Annotated[Decimal, Field(gt=0, max_digits=16, decimal_places=8)]
Purpose = Literal["review", "reader", "verify", "memory", "cognition"]


class ModelBlocked(Exception):
    """Safe to show the author. No call made for this step."""


class ModelFailure(Exception):
    """A response was rejected or the run failed a local invariant."""


class AnswerContentRejected(ModelFailure):
    """A known reply failed the pure, local answer-admission rule."""


class ReturnedAnswerRejected(ModelFailure):
    """An already accounted, identified reply was unusable; never an unknown call."""

    def __init__(self, receipt, kind, message):
        super().__init__(message)
        self.proof = {"receipt": receipt["id"], "key": receipt["key"], "kind": kind,
                      "answer_hash": receipt["answer_hash"],
                      "raw_wire_sha256": receipt.get("raw_wire_sha256")}


def packed(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )


def digest(value) -> str:
    return hashlib.sha256(value if isinstance(value, bytes) else packed(value)).hexdigest()


class Rate(Contract):
    alias: Literal["deepseek-flash", "deepseek-v4-pro"]
    input_cny_per_million: Money
    output_cny_per_million: Money
    context_tokens: int = Field(ge=8192, le=2**21, strict=True)
    output_tokens: int = Field(ge=1024, le=393216, strict=True)
    tokenizer_bound_checked: StrictBool
    thinking: StrictBool = True
    # Operator-attested maximum UTF-8 bytes represented by one input token.
    max_bytes_per_token: int = Field(default=1024, ge=1, le=1024, strict=True)

    @property
    def input_limit(self):
        return self.context_tokens - self.output_tokens - 1024

    def price(self, inputs: int, outputs: int):
        return (
            inputs * self.input_cny_per_million + outputs * self.output_cny_per_million
        ) / 1_000_000


class Permit(Contract):
    authorization_id: UUID
    owner_id: UUID
    book_id: UUID
    purposes: list[Purpose] = Field(min_length=1)
    expires_at: AwareDatetime
    agreement_ref: str = Field(min_length=1, max_length=120)
    manuscript_authorized: StrictBool
    domestic_processing_verified: StrictBool
    retention_verified: StrictBool
    deletion_verified: StrictBool
    no_training_verified: StrictBool
    access_controls_verified: StrictBool
    max_cny: Money
    max_tokens: int = Field(gt=0, strict=True, le=10**10)
    endpoint: Literal["https://api.deepseek.com/chat/completions"]
    models: list[Rate] = Field(min_length=1, max_length=2)

    def rate(self, purpose: str, pro: bool) -> Rate:
        if self.expires_at <= datetime.now(UTC) or purpose not in self.purposes:
            raise ModelBlocked("此书的处理许可已过期或未覆盖本次用途")
        if not all(
            (
                self.manuscript_authorized,
                self.domestic_processing_verified,
                self.retention_verified,
                self.deletion_verified,
                self.no_training_verified,
                self.access_controls_verified,
                self.agreement_ref.strip(),
            )
        ):
            raise ModelBlocked("稿件授权或模型处理条件尚未核实")
        if pro and purpose not in {"verify", "cognition"}:
            raise ModelBlocked("仅独立复核或复杂认知可单独批准使用 Pro")
        alias = "deepseek-v4-pro" if pro else "deepseek-flash"
        choices = [m for m in self.models if m.alias == alias]
        if len(choices) != 1:
            raise ModelBlocked("所选型号未获准或同一型号的计费配置不唯一")
        rate = choices[0]
        if not rate.tokenizer_bound_checked or rate.input_limit < 4096:
            raise ModelBlocked("模型输入计量或可用窗口未经核实")
        return rate


class Policy(Contract):
    permits: list[Permit]


def read_file(var: str, limit: int) -> str:
    path = Path(os.environ.get(var, ""))
    try:
        if path.is_absolute() and path.is_file() and path.stat().st_size <= limit:
            return path.read_text(encoding="utf-8").strip()
    except OSError, UnicodeError:
        raise ModelBlocked("服务端授权或密钥文件不可读") from None
    raise ModelBlocked("服务端未启用受控模型或配置无效")


def authorize(owner_id, book_id, purpose, allow_model, allow_pro):
    if allow_model is not True:
        raise ModelBlocked("尚未授权本轮模型处理，文稿未发送")
    try:
        settings = Policy.model_validate_json(read_file("SNOW_MODEL_POLICY_FILE", 1_048_576))
    except ValidationError:
        raise ModelBlocked("服务端模型授权配置无效") from None
    permits = [
        permit
        for permit in settings.permits
        if permit.book_id == book_id and permit.owner_id == owner_id and purpose in permit.purposes
    ]
    if len(permits) != 1:
        raise ModelBlocked("没有针对本书和此次用途的唯一授权")
    permit = permits[0]
    rate = permit.rate(purpose, allow_pro)
    return permit, rate


def api_key() -> str:
    key = read_file("SNOW_MODEL_KEY_FILE", 4096)
    if not key.isascii() or not key.isprintable() or len(key) < 16 or " " in key:
        raise ModelBlocked("模型凭据缺失或格式无效")
    return key


def settings_ref(permit: Permit, rate: Rate) -> str:
    return digest([TEMPLATE, permit.model_dump(mode="json"), rate.alias])


def check_sources(owner_id, book_id, permissions):
    for access in permissions:
        permit, rate = authorize(owner_id, book_id, access["purpose"], True, access["allow_pro"])
        if settings_ref(permit, rate) != access["policy_ref"]:
            raise ModelBlocked("原审阅资料的授权或配置已变化，不能沿用旧材料")
