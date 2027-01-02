"""Losslessly expand one independently returned Check source table.

A reference is a transport alias, not an evidentiary assertion. Keep the raw
receipt, bind every actual locator in the same visible edition, and pass the
same old domain Check through every existing semantic and publication gate.
"""

from .assessment import Check, CompactCheck
from .check_identity import expand_occurrences, source_id
from .intake import canonical_json
from .policy import digest, packed
from .reading import ScopeError, citation


def expand_check(raw, visible, packet=None):
    compact = CompactCheck.model_validate(raw)
    value = compact.model_dump(mode="json")
    table_rows = value.pop("source_table")
    if packet is None:
        # A standalone source-table shape cannot authorize occurrences.
        packet = {"id": value["id"], "evidence": []}
    if packet["id"] != value["id"]:
        raise ValueError("Wrong source-table owner")
    ids = [row.pop("id") for row in table_rows]
    if set(ids) != {source_id(value["id"], i) for i in range(len(table_rows))} or len(set(ids)) != len(ids):
        raise ValueError("Invalid source-table identities")
    table = dict(zip(ids, table_rows, strict=True))
    keys = [packed(canonical_json(row)) for row in table.values()]
    if len(set(keys)) != len(keys):
        raise ValueError("Duplicate source-table locator")
    used = set()

    def resolve(index):
        if type(index) is not str or index not in table:
            raise ValueError("Source reference outside its own Check")
        used.add(index)
        return table[index].copy()

    value["joins"] = [resolve(index) for index in value["joins"]]
    if semantic := value["semantic"]:
        for field in semantic["fields"]:
            for claim in field["claims"]:
                claim["sources"] = [resolve(index) for index in claim["sources"]]
        if local := semantic["local_scope"]:
            local["sources"] = [resolve(index) for index in local["sources"]]
            for counter in local.get("counterexamples", []):
                counter["source"] = resolve(counter["source"])
            if plan := local.get("plan_audit"):
                for item in plan["outside"]:
                    item["source"] = resolve(item["source"])
                    item["context"] = [resolve(index) for index in item["context"]]
    if used != set(table):
        raise ValueError("Unused source-table locator")

    # Bind the exact location/version/hash in the actual visible scope. A
    # syntactically valid but unbound locator is still expanded unchanged:
    # the existing sequential claim gate must retain an earlier valid
    # counterexample before a later invalid locator, just as in expanded
    # checks. The proof never certifies the invalid locator as source.
    proof, locations = [], set()
    from .reading import Locator
    for identity in ids:
        item = {"id": identity, "locator_hash": digest(canonical_json(table[identity]))}
        try:
            source = citation(Locator.model_validate(table[identity]), visible)
        except ScopeError:
            item["status"] = "unbound"
        else:
            loc = (
                source.chapter_id,
                source.version,
                source.paragraph_id,
                source.start,
                source.end,
                source.quote,
            )
            if loc in locations:
                raise ValueError("Duplicate actual source location")
            locations.add(loc)
            item.update(
                status="bound",
                chapter_id=str(source.chapter_id) if source.chapter_id else None,
                version=source.version,
                paragraph_id=source.paragraph_id,
                start=source.start,
                end=source.end,
                quote_hash=digest(source.quote),
                source_hash=digest(canonical_json(source.model_dump(mode="json"))),
            )
        proof.append(item)
    expand_occurrences(value, packet)
    return Check.model_validate(value), proof
