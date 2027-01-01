"""M1 closed public-fixture controls and independent citation bindings."""

import json
import re
from copy import deepcopy

from app.editorial.policy import digest
from benchmarks.exercise import check_quotes
from benchmarks.review.stimuli import BAR, SOUND, stimulus
from benchmarks.review.trace import blind_reads, exchanges

CHECK_CONTROLS = ("pending-verdict", "support-only")
REASON = "非正式复核对照，故意不支持该条有据判断"
CITATION_FIELDS = ("quote", "quote_chapter", "quote_version")


def fixture_answer(schema, inputs, system, omit=False):
    answer = stimulus(schema, inputs, system, False)
    if schema == "Draft" and not omit:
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
    return answer


def check_control(answer, control):
    changed = deepcopy(answer)
    item = changed["checks"][0]
    assert len(changed["checks"]) == 1 and item["id"].startswith("literary.")
    assert item["support"] is True and item["verdict"] == "supported"
    item["support"] = False
    item["reason"] = REASON
    if control == "pending-verdict":
        item["verdict"] = "pending"
    elif control != "support-only":
        raise ValueError("Unrecognized check control")
    return changed


def unpack(w):
    body = json.loads(w["request"])
    system = body["messages"][0]["content"]
    schema = json.loads(system.split("\n")[-2])["title"]
    return (
        schema,
        json.loads(body["messages"][1]["content"]),
        system,
        json.loads(w["reply"]["choices"][0]["message"]["content"]),
    )


def catalog_binding(chapter, catalog):
    entries = catalog["chapters"]
    if (
        len(entries) != 1
        or entries[0]["id"] != chapter["id"]
        or entries[0]["version"] != chapter["version"]
    ):
        raise ValueError("Actual single-chapter catalog/version is not bound to saved chapter")
    return 1


def validate_first_evidence(capture):
    """Identity and original evidence integrity, never expected candidate disposition."""
    report, tr, wire, chapter = (capture[k] for k in ("report", "trace", "wire", "chapter"))
    if [p["text"] for p in chapter["paragraphs"]] != [BAR, SOUND]:
        raise ValueError("Wrong fixed public manuscript")
    if (
        report["report_revision"] != 1
        or report.get("parent_id") is not None
        or report["stage"] != "published"
        or report["status"] not in ("complete", "partial")
        or (report["chapter_id"], report["version"]) != (chapter["id"], chapter["version"])
    ):
        raise ValueError("First report identity or edition mismatch")
    catalog = capture.get("catalog")
    if capture.get("fixture_mode") and not catalog:
        raise ValueError("Missing actual catalog binding")
    if catalog:
        catalog_binding(chapter, catalog)
        if any(
            catalog[k] != tr[k]
            for k in ("catalog_version", "revision", "memory_version", "profile_version")
        ):
            raise ValueError("Catalog/review snapshot mismatch")
    if (
        len(tr["reports"]) != 1
        or tr["reports"][0]["source_run_id"] != report["run_id"]
        or any(
            tr["reports"][0][k] != report[k]
            for k in ("front", "findings", "assessments", "first_screen", "gaps")
        )
    ):
        raise ValueError("First report/trace publication identity mismatch")
    seen = exchanges(report, tr, wire)
    reads = blind_reads(chapter, report, tr, wire, [], ["literary", "commercial", "free"])
    check_quotes(report["findings"], {chapter["id"]: chapter})
    return seen, reads


def source_fields(chapter, catalog, finding, front):
    """Mirror the actual UI's source selection; expected values never come from DOM."""
    if not catalog:
        return None
    number = catalog_binding(chapter, catalog)
    selected = (
        finding.get("checked_support")
        or next((e for e in finding["evidence"] if front["quote"] in e["quote"]), None)
        or next(iter(finding["evidence"]), None)
    )
    if (
        selected is None
        or selected["chapter_id"] != chapter["id"]
        or selected["version"] != chapter["version"]
    ):
        raise ValueError("First report citation lacks a bound source edition")
    if check_quotes(selected, {chapter["id"]: chapter}) != 1:
        raise ValueError("First report citation lacks an exact saved paragraph location")
    quote = selected["quote"]
    if finding.get("checked_support"):
        quote = quote[:42] + "…" if len(quote) > 42 else quote
    elif front["quote"] in quote:
        quote = front["quote"]
    return {
        "quote_chapter": number,
        "quote_version": selected["version"],
        "quote": quote,
        "source": {
            k: selected[k]
            for k in ("chapter_id", "version", "paragraph_id", "start", "end", "quote")
        },
    }


def citation_parts(text):
    """Parse the raw label and quote independently, preserving uncertainty."""
    prefix, sep, quote = text.partition("　")
    if not sep:
        return {}
    prefix = prefix.removeprefix("系统核验原文 · ")
    parts = re.split(r"\s*·\s*版\s*", prefix, maxsplit=1)
    if len(parts) != 2:
        return {}
    chapter = re.fullmatch(r"第(\d+)章", parts[0].strip())
    version = re.fullmatch(r"\d+", parts[1].strip())
    return {
        "quote": quote,
        "quote_chapter": int(chapter[1]) if chapter else None,
        "quote_version": int(version[0]) if version else None,
    }


def observed_check_variant(before, after):
    """Recognize only the two bounded response deltas, independent of an arm flag."""
    if not (
        isinstance(before, dict)
        and isinstance(after, dict)
        and set(before) == set(after)
        and isinstance(before.get("checks"), list)
        and isinstance(after.get("checks"), list)
        and len(before["checks"]) == len(after["checks"]) == 1
        and {k: v for k, v in before.items() if k != "checks"}
        == {k: v for k, v in after.items() if k != "checks"}
    ):
        return None
    old, new = before["checks"][0], after["checks"][0]
    if not (
        isinstance(old, dict)
        and isinstance(new, dict)
        and set(old) == set(new)
        and isinstance(old.get("id"), str)
        and old["id"].startswith("literary.")
        and old.get("support") is True
        and new.get("support") is False
        and old.get("verdict") == "supported"
        and isinstance(new.get("reason"), str)
        and new["reason"].strip()
    ):
        return None
    changed = {k for k in old if old[k] != new[k]}
    if changed == {"support", "reason"} and new["verdict"] == "supported":
        return "support-only"
    if changed == {"support", "reason", "verdict"} and new["verdict"] == "pending":
        return "pending-verdict"
    return None


def control_observation(capture, rows):
    """Fixed-fixture observation, not a literary judgment. Do not guess missing stages."""
    rep, tr = capture["report"], capture["trace"]
    control = capture.get("check_control")
    arm = control and control["arm"]
    by_route = {row["candidate"]["route"]: row for row in rows}
    expected = {
        "literary": {"status": "kept", "where": "first", "scores": [7, 7]},
        "commercial": {"status": "kept", "where": "first", "scores": [7]},
    }
    actual = {}
    for lane, row in by_route.items():
        actual[lane] = {
            **{k: row["disposition"].get(k) for k in ("status", "where")},
            "scores": [g["score"] for g in rep["assessments"] if g["route"] == lane],
            "candidate_id": row["candidate"]["id"],
            "first_position": row["api_first_position"],
            "finding_status": (row["published_finding"] or {}).get("status"),
        }
    result = {
        "scope": "known public offline fixture; not semantic equivalence or quality",
        "arm": arm,
        "expected_retention": expected,
        "actual": actual,
        "first_observed_difference": None,
        "experiment": "unknown",
        "proof": None,
    }
    if (
        len(rows) != 2
        or set(by_route) != set(expected)
        or [p["text"] for p in capture["chapter"]["paragraphs"]] != [BAR, SOUND]
    ):
        return result
    preserved = all(
        all(actual[lane][k] == v for k, v in spec.items())
        and actual[lane]["first_position"] is not None
        and actual[lane]["finding_status"] == "verified"
        for lane, spec in expected.items()
    )
    if arm and arm not in CHECK_CONTROLS:
        return result
    literary = by_route["literary"]
    prior, unchanged, live = [], [], []
    calls = {c["provider_id"]: c for c in tr["calls"]}
    omitted = capture.get("fixture_mode") == "omit-inspections"
    for pos, w in enumerate(capture["wire"]):
        schema, inputs, system, answer = unpack(w)
        call = calls[w["reply"]["id"]]
        try:
            normal = fixture_answer(schema, inputs, system, omitted)
        except AssertionError, KeyError, ValueError:
            return result
        info = {
            "route": call["route"],
            "stage": call["stage"],
            "receipt": call["id"],
            "position": pos,
            "input_hash": call["input_hash"],
            "answer_hash": call["answer_hash"],
        }
        target = call["stage"] == "check" and call["route"] == "literary"
        if target and (answer != normal or arm):
            variant = observed_check_variant(normal, answer) if schema == "Checks" else None
            if variant is None:
                return result
            if arm:
                try:
                    changed_expected = check_control(normal, arm)
                except AssertionError, KeyError, ValueError:
                    return result
                if (
                    variant != arm
                    or control.get("provider_id") != w["reply"]["id"]
                    or control.get("request_sha256") != digest(w["request"].encode())
                    or control.get("before") != normal
                    or control.get("after") != answer
                    or answer != changed_expected
                ):
                    return result
            # A changed response alone is not a candidate-linked diagnosis.
            # The actual checked seal and the actual candidate row must both
            # bind that response to the original literary candidate.
            row = answer["checks"][0]
            seals = [
                x for x in tr["seals"] if x.get("receipt") == call["id"] and x["stage"] == "checked"
            ]
            if (
                row["id"] != literary["candidate"]["id"]
                or len(seals) != 1
                or len(seals[0]["checks"]) != 1
                or any(seals[0]["checks"][0].get(k) != v for k, v in row.items())
                or len(literary["checks"]) != 1
                or literary["checks"][0]["receipt"] != call["id"]
                or any(
                    literary["checks"][0].get(k) != row[k]
                    for k in ("id", "support", "verdict", "reason")
                )
            ):
                return result
            changed_fields = sorted(
                k for k in normal["checks"][0] if normal["checks"][0][k] != row[k]
            )
            live.append(
                {
                    **info,
                    "variant": variant,
                    "changed_fields": changed_fields,
                    "provider_id": w["reply"]["id"],
                    "baseline_check_sha256": digest(normal),
                    "observed_check_sha256": digest(answer),
                    "checked_candidate": row["id"],
                    "baseline_check": normal["checks"][0],
                    "observed_check": row,
                }
            )
        else:
            # Recompute every non-target actual response against its own
            # actual request (later requests may change because a card was held).
            if answer != normal:
                return result
            unchanged.append(info)
            if call["stage"] in ("read", "draft"):
                prior.append(info)
    if not live and not arm:
        result["experiment"] = "met" if preserved else "not_met"
        return result
    if (
        len(prior) != 6
        or {(x["route"], x["stage"]) for x in prior}
        != {
            (lane, stage)
            for lane in ("literary", "commercial", "free")
            for stage in ("read", "draft")
        }
        or len(live) != 1
        or len(unchanged) + 1 != len(capture["wire"])
        or any(x["position"] >= live[0]["position"] for x in prior if x["route"] == "literary")
        or literary["candidate"].get("judgment") != "保留抽回半寸的动作"
        or [q.get("quote") for q in literary["candidate"]["evidence"]] != [BAR]
        or not all(q.get("verified_chapter_location") for q in literary["candidate"]["evidence"])
    ):
        return result
    a = actual["literary"]
    c = actual["commercial"]
    lit_grades = [g for g in rep["assessments"] if g["route"] == "literary"]
    established_outcome = (
        a["status"] == "pending"
        and a["where"] == "detail"
        and a["finding_status"] == "pending"
        and a["first_position"] is None
        and a["scores"] == [None, None]
        and {g["dimension"] for g in lit_grades} == {"文学完成度", "作者意图达成"}
        and all(not g["finding_ids"] for g in lit_grades)
        and all(c[k] == v for k, v in expected["commercial"].items())
        and c["first_position"] == 1
        and c["finding_status"] == "verified"
        and rep["status"] == "partial"
        and len(rep["gaps"]) == 4
        and len(capture["wire"]) == 13
    )
    if not arm and not established_outcome:
        # A response variation without its expected bound disposition is not
        # sufficient for this narrow unannounced-fault localization.
        return result
    result["first_observed_difference"] = "check"
    result["proof"] = {
        "source": "declared_fixture_control" if arm else "unannounced_fixture_deviation",
        "read_draft_same_fixture_receipts": prior,
        "other_responses_same_fixture_given_actual_inputs": unchanged,
        "changed_check_receipt": live[0]["receipt"],
        "changed_fields": live[0]["changed_fields"],
        "actual_change": live[0],
        "bound_outcome_established": established_outcome,
    }
    # Observing an undeclared defect does not satisfy the normal keep
    # expectation and is never admitted as one of the named experiments.
    result["experiment"] = "met" if arm and established_outcome else "not_met"
    return result
