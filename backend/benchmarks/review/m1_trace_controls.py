"""Paired, explicitly synthetic instrumentation controls; not author evaluation.

Each side is a *copy of observations*, not a forged provider receipt. Fixtures are
about a made-up door action, without private rubric, hidden reasoning or novel text.
None of these copies is accepted by the observed HTTP/DOM capture entry point.
"""

from copy import deepcopy

STAGES = ("read", "draft", "check", "grade", "rank", "api", "viewport")


def compare(reference, observed):
    """Compare two records of one controlled item. Null is unknown, not negation.

    Changes before a gap can be localized. If the gap precedes the first observed
    change, report only that change, not a speculative origin.
    """
    if reference["identity"] != observed["identity"]:
        raise ValueError("unpaired control")
    changes, unknown = [], []
    for stage in STAGES:
        lhs, rhs = reference["stages"].get(stage), observed["stages"].get(stage)
        if lhs is None or rhs is None:
            unknown.append(stage)
        elif lhs != rhs:
            changes.append(
                {
                    "stage": stage,
                    "fields": sorted(
                        k for k in lhs.keys() | rhs.keys() if lhs.get(k) != rhs.get(k)
                    ),
                    "expected": lhs,
                    "observed": rhs,
                }
            )
    first = changes[0]["stage"] if changes else None
    localized = first and not any(STAGES.index(g) < STAGES.index(first) for g in unknown)
    return {
        "status": "partial" if unknown else "diverged" if first else "preserved",
        "first_difference": first if localized else None,
        "first_observed_difference": first,
        "changes": changes,
        "unobserved": unknown,
    }


def control_copies():
    retained = {
        "identity": "synthetic/door-action/one",
        "source": "synthetic_projection_not_product_or_browser",
        "stages": {
            "read": {"quote": "门闩又抽回半寸。", "effect": "犹豫可见"},
            "draft": {"present": True, "action": "keep", "direction": "保留抽回动作"},
            "check": {"supported": True, "eligible": True, "reason": "动作与所引文字相符"},
            "grade": {"score": 7, "criterion": "动作如何呈现迟疑", "linked": True},
            "rank": {"position": 1, "reason": "先给出有证据可核的动作"},
            "api": {"position": 1, "judgment": "保留抽回动作", "quote": "门闩又抽回半寸。"},
            "viewport": {"position": 1, "judgment": "保留抽回动作", "quote": "门闩又抽回半寸。"},
        },
    }
    copies = {
        key: deepcopy(retained)
        for key in (
            "retained",
            "unrelated_metadata",
            "highlight_lost_in_draft",
            "reversed_and_scored",
            "valid_opinion_held",
            "api_browser_disagree",
            "not_observed",
        )
    }
    copies["unrelated_metadata"]["operator_note"] = "irrelevant label outside observed responses"
    missing = copies["highlight_lost_in_draft"]["stages"]
    # Empty is known absent in a fully observed list; None means we didn't capture the list.
    for stage in STAGES[1:]:
        missing[stage] = {"present": False}
    wrong = copies["reversed_and_scored"]["stages"]
    wrong["draft"].update(action="revisit", direction="去掉抽回动作")
    wrong["check"]["reason"] = "替身未拦截反转建议"
    # Failure persists through an unchanged linked score of seven; keep it, not a fabricated zero.
    wrong["api"]["judgment"] = wrong["viewport"]["judgment"] = wrong["draft"]["direction"]
    held = copies["valid_opinion_held"]["stages"]
    held["check"].update(supported=False, eligible=False, reason="故意暂停有依据的意见")
    held["grade"].update(score=None, linked=False)
    for stage in ("rank", "api", "viewport"):
        held[stage] = {"present": False}
    copies["api_browser_disagree"]["stages"]["viewport"]["quote"] = "门闩没有动。"
    copies["not_observed"]["stages"]["viewport"] = None
    return retained, copies


def run_controls():
    baseline, cases = control_copies()
    expectations = {
        "retained": ("preserved", None),
        "unrelated_metadata": ("preserved", None),
        "highlight_lost_in_draft": ("diverged", "draft"),
        "reversed_and_scored": ("diverged", "draft"),
        "valid_opinion_held": ("diverged", "check"),
        "api_browser_disagree": ("diverged", "viewport"),
        "not_observed": ("partial", None),
    }
    rows = []
    for name, actual in cases.items():
        status, first = expectations[name]
        comparison = compare(baseline, actual)
        rows.append(
            {
                "case": name,
                "expected": {"status": status, "first_difference": first},
                "observed": comparison,
                "copy": actual,
                "instrument_pass": (comparison["status"], comparison["first_difference"])
                == (status, first),
            }
        )
    return {"source": baseline["source"], "reference": baseline, "cases": rows}
