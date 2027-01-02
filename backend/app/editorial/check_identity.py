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
    return {
        "evidence_ids": [evidence_id(packet["id"], i) for i in range(len(packet["evidence"]))],
        "source_prefix": f"S:{namespace(packet['id'])}:",
    }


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
