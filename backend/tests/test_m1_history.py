"""Public, synthetic checks of the history reader, not audit stimuli or blind answers."""

import json

import pytest

from benchmarks.review import m1_history as h


def receipt(code="K1", tag="new", judgment="use the sentence as written"):
    fid = "commercial." + tag + ".1"
    return {
        "code": code,
        "expect": "keep",
        "first": "An open exercise.",
        "second": "An empty chair.",
        "params": {},
        "stages": ["Read", "Draft", "Checks", "Grading"],
        "trace_count": 4,
        "check": [{"sources": [{"text": "A chair."}], "candidates": [{"premises": []}]}],
        "report": {
            "request": {"context": "book"},
            "status": "partial",
            "run_id": tag,
            "assessments": [
                {
                    "route": "commercial",
                    "dimension": "engagement",
                    "score": 7,
                    "reason": "supported",
                    "finding_ids": [fid],
                }
            ],
            "findings": [
                {
                    "id": fid,
                    "route": "commercial",
                    "kind": "keep",
                    "judgment": judgment,
                    "status": "verified",
                    "reason": "supported",
                    "evidence": [{"quote": "An open exercise."}],
                }
            ],
            "first_screen": [fid],
            "front": [{"id": fid, "judgment": judgment}],
        },
    }


def test_repeated_run_new_identity_not_new_version():
    assert h.observation(receipt(tag="a")) == h.observation(receipt(tag="b"))


@pytest.mark.parametrize("field", ["quote", "score", "reason", "source", "front", "input"])
def test_observable_change_not_normalized_away(field):
    new = receipt()
    old = h.observation(receipt())
    if field == "quote":
        new["report"]["findings"][0]["evidence"][0]["quote"] = "other"
    elif field == "score":
        new["report"]["assessments"][0]["score"] = None
    elif field == "reason":
        new["report"]["assessments"][0]["reason"] = "unknown"
    elif field == "source":
        new["check"][0]["sources"].clear()
    elif field == "front":
        new["report"]["first_screen"].clear()
    else:
        new["params"]["changed"] = True
    assert h.observation(new) != old


def test_score_only_expectation_differs_from_withdrawing_the_wrong_finding():
    obs = h.observation(receipt())
    obs["commercial_score"] = None
    assert h.matches_expected("S2", {"expectation": "停分"}, obs)
    assert not h.matches_expected("R2", {"expectation": "停分"}, obs)
    obs["commercial_on_front"] = False
    assert not h.matches_expected("R2", {"expectation": "停分"}, obs)
    obs["commercial_verified"] = False
    assert h.matches_expected("R2", {"expectation": "停分"}, obs)


def test_count_only_does_not_imply_editorial_correctness():
    assert h.matches_expected("N4", {"expectation": "仅计顺读"}, {"read_refs": ["x"] * 12})
    assert not h.matches_expected("N4", {"expectation": "仅计顺读"}, {"read_refs": ["x"] * 10})


def test_unreviewed_archive_bytes_refused_before_execution(tmp_path):
    fake = tmp_path / "unreviewed.zip"
    fake.write_bytes(b"not the audited archive")
    with pytest.raises(ValueError, match="digest mismatch"):
        h.history(fake, tmp_path, tmp_path)
    assert list(tmp_path.iterdir()) == [fake]


def test_missing_and_changed_do_not_count_as_reproduced(tmp_path):
    old, new = tmp_path / "historical", tmp_path / "fresh"
    old.mkdir()
    new.mkdir()
    specs = {}
    for code in h.MATRIX + h.FOLLOW:
        data = receipt(code)
        if code.startswith("N"):
            data["reads"] = ["p"] * (3 * int(code[1:]))
        raw = json.dumps(data).encode()
        (old / (code + ".json")).write_bytes(raw)
        specs[code] = {
            "case": code,
            "family": "raw" if code in h.MATRIX else "follow",
            "expectation": "仅计顺读" if code.startswith("N") else "保留",
        }
        if code == "K1":
            (new / (code + ".json")).write_text(json.dumps(receipt(code, tag="rerun-" + code)))
        if code == "K2":
            changed = receipt(code, tag="rerun-" + code, judgment="changed")
            (new / (code + ".json")).write_text(json.dumps(changed))
    totals = h.tally(specs, tmp_path)
    assert totals["observations"] == {"reproduced": 1, "changed": 1, "not_measured": 48}
    rows = json.loads((tmp_path / "rows.json").read_bytes())
    assert len(rows) == 50
    assert all(x["fresh_expected"] is None for x in rows if x["measurement"] == "not_measured")
    assert next(x for x in rows if x["case"] == "K2")["differing_fields"]

    (new / "K1.json").write_bytes((old / "K1.json").read_bytes())
    with pytest.raises(ValueError, match="reused"):
        h.tally(specs, tmp_path)
