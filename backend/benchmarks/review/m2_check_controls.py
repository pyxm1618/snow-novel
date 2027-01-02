"""Explicit compact synthetic replies. Never a product response transformer."""

from copy import deepcopy

from app.editorial.check_identity import evidence_id, source_id


def source_table_control(check):
    """Represent every supplied locator once, retaining exact witness order."""
    result = deepcopy(check)
    table = []

    def ref(locator):
        assert type(locator.get("start")) is int, "Control requires an exact actual offset"
        if locator not in table:
            table.append(locator)
        return source_id(result["id"], table.index(locator))

    result["joins"] = [ref(locator) for locator in result.get("joins", [])]
    if semantic := result.get("semantic"):
        for field in semantic["fields"]:
            for claim in field["claims"]:
                claim["sources"] = [ref(locator) for locator in claim["sources"]]
        if local := semantic.get("local_scope"):
            local["sources"] = [ref(locator) for locator in local["sources"]]
            if local.get("occurrences") is not None:
                local["occurrences"] = [evidence_id(result["id"], i) for i in local["occurrences"]]
            for counter in local.get("counterexamples", []):
                counter["source"] = ref(counter["source"])
    result["source_table"] = [{"id": source_id(result["id"], i), **loc} for i, loc in enumerate(table)]
    return result
