"""Source-only initial-observation linkage. A declared relationship is not merit."""
from collections import Counter, defaultdict
from typing import Annotated

from pydantic import StringConstraints, ValidationError

from .contracts import Contract
from .reading import Locator, ScopeError, citation


class HypothesisRef(Contract):
    id: Annotated[str, StringConstraints(min_length=1, max_length=80, strict=True)]
    content_hash: Annotated[str, StringConstraints(min_length=64, max_length=64, strict=True)]


def draft_hypotheses(ledger, receipt, visible):
    """Expose only approved hypothesis identifiers and usable source locations.

    An observation originally related to carry text may be a hypothesis, but
    an anchor not in this actual draft input cannot serve as its draft proof.
    """
    def available(items):
        result = []
        for item in items:
            try:
                e = citation(Locator(ref=item["ref"], start=item["start"], quote=item["quote"]), visible)
                if e.end == item["end"]:
                    # The draft already receives actual text. The pointer is
                    # sufficient, and is not an independent claim of fact.
                    result.append(item)
            except ScopeError:
                continue
        return result

    return [
        {"id": row["id"], "content_hash": row["content_hash"], "read_receipt": receipt,
         "projected_path": row["projected_path"], "role": "hypothesis_not_finding",
         "original_anchors": available(row["confirmed_anchors"]),
         "supporting_context": available(row["supporting_context"]),
         "counter_context": available(row["counter_context"])}
        for row in ledger
        if row["disposition"] in {"admitted", "restated"} and row["projected_path"]
    ]


def source_lineage(hypotheses, numbered, declined):
    """Report model-declared relations, never infer omissions from word overlap."""
    known = {(h["id"], h["content_hash"]): h for h in hypotheses}
    links = defaultdict(list)
    rejects = []
    invalid = 0

    def parsed(values, limit):
        nonlocal invalid
        if not isinstance(values, list) or len(values) > limit:
            # Optional measurement metadata must never invalidate an otherwise
            # valid editorial candidate or the whole independently checked lane.
            invalid += 1
            return []
        items = []
        for value in values:
            try:
                ref = HypothesisRef.model_validate(value)
                key = (ref.id, ref.content_hash)
            except ValidationError:
                invalid += 1
                continue
            if key not in known:
                invalid += 1
                continue
            items.append(key)
        counts = Counter(items)
        invalid += sum(n - 1 for n in counts.values())
        return list(counts)

    for identity, refs in numbered:
        for key in parsed(refs, 12):
            links[key].append(identity)
    rejects.extend(parsed(declined, 132))
    return {
        "invalid_links": invalid,
        "units": [
            {"id": h["id"], "content_hash": h["content_hash"],
             "read_receipt": h["read_receipt"], "candidate_ids": links[key],
             "disposition": (
                 "conflicting_declarations" if links[key] and key in rejects else
                 "reported_candidate" if links[key] else
                 "reported_not_proposed" if key in rejects else
                 "relation_unknown"
             )}
            for key, h in known.items()
        ],
    }
