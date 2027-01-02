"""Resource bounds for exact known calls, never a guessed vendor token count."""

import json
from decimal import Decimal

from .check_identity import source_id
from .gateway import serialize
from .policy import ModelBlocked, digest, packed

_FIELDS = ("judgment", "effect", "condition", "alternative", "direction", "cost", "priority_reason")


def known_check_material(packet):
    """Transparent sizing proxy for the known compact response material.

    This is neither an output-token prediction nor a ceiling on independently
    extracted claims. Exact future semantic witnesses remain unknown.
    """
    locations = []
    for loc in [*packet["evidence"], *packet["counter"]]:
        if loc not in locations:
            locations.append(loc)
    shape = {
        "id": packet["id"],
        "evidence_relevant": [False] * len(packet["evidence"]),
        "counter_relevant": [False] * len(packet["counter"]),
        "premises": [False] * len(packet["premises"]),
        "fields": [
            {"field": field, "text": packet[field], "coverage": "complete", "claims": []}
            for field in _FIELDS
        ],
        "source_table": [
            {"id": source_id(packet["id"], i), **locator}
            for i, locator in enumerate(locations)
        ],
        "original_fact_material": packet["premises"],
        "criterion_ids": packet["criterion_ids"],
        "reason": "",
        "verdict": "supported",
        "checked_extent": packet["extent"],
        "right_perspective": True,
        "goal_matched": True,
        "support": True,
        "safe": True,
        "advice_consistent": True,
    }
    return len(packed(shape))


def check_batches(rate, system, inputs, initial_groups):
    """Split only at stable candidate boundaries; never shorten any source.

    Retain the old input grouping and use a byte-sized known-material proxy
    as an additional batching trigger. Bytes are NOT the provider's token
    count: a large singleton is not rejected on the proxy alone.
    """
    for original in initial_groups:
        group, size = [], 2
        for packet in original:
            material = known_check_material(packet) + 1
            tentative = [*group, packet]
            try:
                serialize(rate, system, {**inputs, "candidates": tentative})
            except ModelBlocked:
                if not group:
                    raise
                exact_input_fits = False
            else:
                exact_input_fits = True
            if group and (not exact_input_fits or size + material > rate.output_tokens):
                yield group
                group, size = [], 2
                # Even one candidate may not fit the complete actual input.
                serialize(rate, system, {**inputs, "candidates": [packet]})
            group.append(packet)
            size += material
        if group:
            yield group


def exact_step(rate, route, stage, part, system, payload):
    raw = serialize(rate, system, payload)
    # Every authorized Rate attests at most 1024 UTF-8 bytes per token.
    # Use this universal lower bound here; the gateway still enforces the
    # operator's possibly stronger bound on each actual receipt. This is
    # reproducible without pretending a replay knows a hidden operator rate.
    size = sum(len(m["content"].encode()) for m in json.loads(raw)["messages"])
    upper, lower, output = len(raw) + 1024, max(2, (size + 1023) // 1024), rate.output_tokens
    return {
        "key": f"{route}.{stage}.{part}",
        "stage": stage,
        "input_hash": digest(raw),
        "input_bytes": len(raw),
        "input_upper": upper,
        "input_lower": lower,
        "output_reserve": output,
        "reservation_units": upper + output,
    }


def exact_requests(rate, route, requests, instruction):
    result = []
    for stage, part, prompt, payload, schema in requests:
        step = exact_step(rate, route, stage, part, instruction(prompt, schema), payload)
        if schema.__name__ == "Checks":
            step.update(
                candidate_ids=[p["id"] for p in payload["candidates"]],
                known_output_material_utf8=sum(
                    known_check_material(p) for p in payload["candidates"]
                ),
                source_table_slots_per_check=532,
                additional_claims_unknown=True,
            )
        result.append(step)
    return result


def known_sequence_need(rate, steps):
    """Provable feasibility floor for a *known mandatory* exact sequence.

    Each call reserves its full transport upper bound. Before a later one,
    successful earlier calls must have spent at least the operator's input
    lower bound plus one completion token. The actual spend may be larger
    and unknown conditional branches are deliberately excluded. Never sum
    all reservations as if they were permanently spent.
    """
    spent, cost = 0, Decimal(0)
    need, need_cost, limiting = 0, Decimal(0), None
    for step in steps:
        amount = spent + step["reservation_units"]
        money = cost + rate.price(step["input_upper"], step["output_reserve"])
        if amount > need:
            need, limiting = amount, step["key"]
        need_cost = max(need_cost, money)
        spent += step["input_lower"] + 1
        cost += rate.price(step["input_lower"], 1)
    return need, need_cost, limiting


def plan_record(rate, route, steps):
    need, cost, _ = known_sequence_need(rate, steps)
    return {
        "stage": "resource_plan",
        "route": "resource",
        "for_route": route,
        "steps": steps,
        "known_sequence_min_start_units": need,
        "known_sequence_min_start_cost": str(cost),
        "scope": "exact_known_required_calls_only_not_future_actual_usage",
    }
