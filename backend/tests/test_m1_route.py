"""Pure comparison checks; actual browser controls run via m1_route.sh."""

import copy

import pytest

from benchmarks.review.m1_route_test import observe_view


def example():
    # This independently exercises the capture summary contract; it does not
    # replace the browser's real text/visibility capture or the separate trace.
    front = {
        "id": "f",
        "judgment": "保留抽回动作",
        "effect": "表现迟疑",
        "condition": "尚不揭名",
        "priority_reason": "先表明态度",
        "cost": "失去回旋",
        "quote": "抽回门闩",
    }
    finding = {**front, "kind": "keep", "evidence": [{"quote": front["quote"]}]}
    card = {
        **front,
        "kind": "keep",
        "css_kind": "keep",
        "visible_fields": [*[k for k in front if k != "id"], "kind"],
    }
    return (
        {"first_screen": ["f"], "front": [front], "findings": [finding]},
        {"cards": [card], "ui_received_same_first_report": True},
    )


@pytest.mark.parametrize(
    "changes,hidden,expected",
    [
        ({}, None, []),
        ({"kind": "revisit"}, None, [("kind", "mismatch"), ("css_kind", "mismatch")]),
        ({"judgment": "删除抽回动作"}, None, [("judgment", "mismatch")]),
        ({"kind": None}, None, [("kind", "unavailable")]),
        ({}, "kind", [("kind", "not_visible")]),
    ],
)
def test_m1_route_capture_keeps_product_discrepancies(changes, hidden, expected):
    report, screen = example()
    prior = copy.deepcopy(report)
    screen["cards"][0].update(changes)
    if hidden:
        screen["cards"][0]["visible_fields"].remove(hidden)
    got = observe_view(report, screen)
    assert [(r["field"], r["status"]) for r in got] == expected
    assert report == prior


def test_m1_route_missing_card_observation_not_acquisition_failure():
    report, screen = example()
    screen["cards"].clear()
    assert observe_view(report, screen) == [
        {
            "id": None,
            "field": "primary_ids",
            "expected": ["f"],
            "observed": [],
            "status": "mismatch",
        }
    ]


def test_m1_route_duplicate_identity_or_wrong_response_still_fails_acquisition():
    report, screen = example()
    screen["cards"].append(screen["cards"][0])
    with pytest.raises(AssertionError):
        observe_view(report, screen)
    screen["cards"].pop()
    screen["ui_received_same_first_report"] = False
    with pytest.raises(AssertionError):
        observe_view(report, screen)
