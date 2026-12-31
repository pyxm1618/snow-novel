"""Offline transport and authorization tests. No provider requests."""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.editorial.contracts import ReviewRequest
from app.editorial.gateway import UnknownUsage, parse_receipt, serialize
from app.editorial.policy import ModelBlocked, Permit, Rate, api_key, authorize, packed


@pytest.fixture
def rate():
    return Rate(
        alias="deepseek-flash",
        input_cny_per_million="2",
        output_cny_per_million="8",
        tokenizer_bound_checked=True,
        context_tokens=16000,
        output_tokens=4096,
    )


@pytest.fixture
def permit(rate):
    return Permit(
        authorization_id=uuid4(),
        book_id=uuid4(),
        owner_id=uuid4(),
        purposes=["review", "reader"],
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        agreement_ref="test-only",
        manuscript_authorized=True,
        domestic_processing_verified=True,
        retention_verified=True,
        deletion_verified=True,
        no_training_verified=True,
        access_controls_verified=True,
        max_cny="1",
        max_tokens=100000,
        endpoint="https://api.deepseek.com/chat/completions",
        models=[rate],
    )


def test_server_and_author_approval(tmp_path, monkeypatch, permit):
    path = tmp_path / "policy"
    path.write_bytes(packed({"permits": [permit.model_dump(mode="json")]}))
    monkeypatch.setenv("SNOW_MODEL_POLICY_FILE", str(path))
    monkeypatch.delenv("SNOW_MODEL_KEY_FILE", raising=False)
    owner = permit.owner_id
    book = permit.book_id
    assert authorize(owner, book, "review", True, False)[0] == permit
    for args in [
        (uuid4(), book, "review", True),
        (owner, uuid4(), "review", True),
        (owner, book, "review", False),
        (owner, book, "memory", True),
    ]:
        with pytest.raises(ModelBlocked):
            authorize(*args, False)
    with pytest.raises(ModelBlocked):
        api_key()
    for field in [
        "retention_verified",
        "deletion_verified",
        "access_controls_verified",
        "domestic_processing_verified",
        "manuscript_authorized",
        "no_training_verified",
    ]:
        with pytest.raises(ModelBlocked):
            permit.model_copy(update={field: False}).rate("reader", False)
    with pytest.raises(ModelBlocked):
        permit.rate("review", True)
    with pytest.raises(ModelBlocked):
        permit.model_copy(update={"expires_at": datetime.now(UTC)}).rate("review", False)


def test_review_contract_rejects_new_authority_or_invalid_scope():
    for changes in [
        {"scope": "selection"},
        {"scope": "volume"},
        {"mode": "reader"},
        {"mode": "focused", "criteria": []},
        {"allow_model": "true"},
        {"endpoint": "https://example.invalid"},
        {"max_tokens": 0},
    ]:
        with pytest.raises(ValidationError):
            ReviewRequest.model_validate({"operation_id": uuid4(), "scope": "book", **changes})


def test_stateless_payload_limit(rate):
    body = json.loads(serialize(rate, "只核原文", {"core": ["𠮷🙂"]}))
    assert "temperature" not in body and body["thinking"] == {"type": "enabled"}
    assert json.loads(body["messages"][1]["content"]) == {"core": ["𠮷🙂"]}
    with pytest.raises(ModelBlocked):
        serialize(rate, "一", {"core": ["门" * 4000]})


def test_usage_known_but_cutoff_outputs_not_valid(rate):
    reply = {
        "id": "r1",
        "model": rate.alias,
        "usage": {
            "prompt_tokens": 150,
            "completion_tokens": 75,
            "total_tokens": 225,
            "prompt_cache_hit_tokens": 7,
        },
        "choices": [
            {
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "reasoning_content": "private",
                    "content": '{"a":1}',
                },
            }
        ],
    }
    meta, result = parse_receipt(packed(reply), rate, 200)
    assert result == {"a": 1} and meta["model_revision"] is None and meta["cache_hit_tokens"] == 7
    assert "private" not in str(meta)
    for content in ["", '{"a":1,"a":2}', "[]", '{"a":NaN}', '{"a":"\\u0000"}']:
        reply["choices"][0]["message"]["content"] = content
        assert parse_receipt(packed(reply), rate, 200)[1] is None
    reply["choices"][0]["finish_reason"] = "length"
    reply["choices"][0]["message"]["content"] = '{"a":1}'
    assert parse_receipt(packed(reply), rate, 200)[0]["status"] == "invalid"
    for invalid in [
        {"usage": {}},
        {"id": None},
        {"model": "other"},
        {"usage": {"prompt_tokens": 150, "completion_tokens": 75, "total_tokens": 200}},
    ]:
        with pytest.raises(UnknownUsage):
            parse_receipt(packed({**reply, **invalid}), rate, 200)
    with pytest.raises(UnknownUsage):
        parse_receipt(packed(reply), rate, 149)


@pytest.mark.parametrize(
    "adjustment",
    [
        {"completion_tokens": 0, "total_tokens": 160},
        {"completion_tokens_details": {"reasoning_tokens": 51}},
        {"completion_tokens_details": {"reasoning_tokens": -1}},
        {"completion_tokens_details": {"reasoning_tokens": "10"}},
        {"prompt_cache_hit_tokens": 35, "prompt_cache_miss_tokens": 128},
        {"prompt_tokens": 1, "total_tokens": 51},
    ],
)
def test_impossible_metering_requires_reconciliation(rate, adjustment):
    usage = {"prompt_tokens": 160, "completion_tokens": 50, "total_tokens": 210, **adjustment}
    reply = {
        "id": "r2",
        "model": rate.alias,
        "usage": usage,
        "choices": [
            {"finish_reason": "stop", "message": {"role": "assistant", "content": '{"review":1}'}}
        ],
    }
    with pytest.raises(UnknownUsage):
        parse_receipt(packed(reply), rate, 500)


def test_input_lower_bound_is_operator_checked(rate):
    from app.editorial.gateway import minimum_prompt_tokens

    calibrated = rate.model_copy(update={"max_bytes_per_token": 10})
    payload = serialize(calibrated, "读正文", {"core": "长" * 1000})
    assert minimum_prompt_tokens(payload, calibrated) > 300
