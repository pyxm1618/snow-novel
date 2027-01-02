"""Explicit synthetic controls for the new read intake, never model judgments."""


def source(row):
    text = row["text"]
    return {"ref": row["ref"], "start": row["start"], "quote": text[: min(len(text), 36)]}


def synthetic_read_checks(payload):
    """Use actual visible origins to exercise the new protocol, not claim merit."""
    core, carry = payload["core"], payload.get("carry", [])
    first = [source(r) for r in core if r["text"].strip()][:1]
    orders = {r["ref"]: i for i, r in enumerate(core)}
    result = []
    for unit in payload["read_units"]:
        kind, body = unit["kind"], unit["content"]
        proof = first
        if kind == "effects":
            proof = [body["source"]] if isinstance(body, dict) and isinstance(body.get("source"), dict) else []
        elif kind == "note" and isinstance(body, dict) and body.get("sources"):
            proof = body["sources"]
        elif kind == "seam":
            proof = [*first, *[source(r) for r in carry if r["text"].strip()][:1]]
        elif kind == "scenes":
            proof = (
                [
                    source(r)
                    for r in core[orders[body["first"]] : orders[body["last"]] + 1]
                    if r["text"].strip()
                ][:1]
                if isinstance(body, dict) and isinstance(body.get("first"), str)
                and isinstance(body.get("last"), str)
                and body["first"] in orders and body["last"] in orders else []
            )
        result.append({
            "id": unit["id"], "content_hash": unit["content_hash"],
            "coverage": "complete", "role": "question" if kind == "queries" else "observation",
            "evidence": proof, "restatement": None,
        })
    return result
