"""Private JSON intake helpers; no model text is admitted by receipt collection."""

import json

from pydantic import ConfigDict, JsonValue, TypeAdapter

# The expected item types are advertised on the wire. The raw container is
# validated as JSON, and the actual typed item is admitted by its projector.
RAW_JSON = TypeAdapter(JsonValue, config=ConfigDict(allow_inf_nan=False))


def original_json(value):
    return RAW_JSON.validate_python(value, strict=True)


def canonical_json(value):
    """Stable JSON object key order for structural unit hashes, not wire bytes."""
    return json.loads(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False))


def same_json(left, right):
    """JSONB reorders keys/normalizes numeric spellings; preserve all actual types otherwise."""
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(same_json(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(same_json(a, b) for a, b in zip(left, right, strict=True))
    return left == right
