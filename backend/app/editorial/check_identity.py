"""Candidate-local transport names, not facts or source authorization."""
from typing import Annotated

from pydantic import StringConstraints

from .policy import digest

EvidenceId = Annotated[str, StringConstraints(strict=True, pattern=r"^E:[0-9a-f]{16}:[0-9]+$")]
SourceId = Annotated[str, StringConstraints(strict=True, pattern=r"^S:[0-9a-f]{16}:[0-9]+$")]


def namespace(identity):
    return digest(identity)[:16]


def evidence_id(identity, index):
    return f"E:{namespace(identity)}:{index}"


def source_id(identity, index):
    return f"S:{namespace(identity)}:{index}"


def packet_identity(packet):
    names = {
        "evidence_ids": [evidence_id(packet["id"], i) for i in range(len(packet["evidence"]))],
        "source_prefix": f"S:{namespace(packet['id'])}:",
    }
    if packet.get("comparison_plan"):
        from .intake import canonical_json

        names["comparison_plan_id"] = digest(canonical_json(packet["comparison_plan"]))
    return names


def occurrence_indices(values, packet):
    """Only candidate original evidence identities, never source-table names."""
    if values is None:
        return None
    if not isinstance(values, list):
        raise TypeError("Invalid original evidence identity list")
    expected = packet_identity(packet)["evidence_ids"]
    if any(type(value) is not str or value not in expected for value in values):
        raise ValueError("Wrong candidate evidence identity")
    if len(set(values)) != len(values):
        raise ValueError("Duplicate original evidence identity")
    return [expected.index(value) for value in values]


def expand_occurrences(value, packet):
    semantic = value.get("semantic")
    local = semantic.get("local_scope") if isinstance(semantic, dict) else None
    if isinstance(local, dict) and "occurrences" in local:
        local["occurrences"] = occurrence_indices(local["occurrences"], packet)

def typed_packet(packet):
    """The Check sees only original E names, never ambiguous Draft ordinals.

    Draft raw/domain data is untouched; this is the independent request
    projection. Invalid original occurrences remain explicit null, never
    assigned a plausible replacement identity.
    """
    names = packet_identity(packet)
    ids = names["evidence_ids"]

    def name(index):
        return ids[index] if type(index) is int and 0 <= index < len(ids) else None

    result = {**packet, **names, "premises": [
        {**fact, "source": name(fact["source"])} for fact in packet["premises"]
    ]}
    if "comparison_occurrences" in packet:
        result["comparison_occurrences"] = [name(index) for index in packet["comparison_occurrences"]]
    return result
