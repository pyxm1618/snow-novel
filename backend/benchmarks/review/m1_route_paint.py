"""Bind the fixed-viewport optical witnesses to the raw browser capture."""

from hashlib import sha256
from pathlib import Path

METHOD = "text-mask-raster-v1"


def demonstrated(record, restored):
    """True only for the conservative style + geometry + grapheme paint witness."""
    if not isinstance(record, dict) or not restored:
        return False
    p = record.get("paint")
    if (
        not isinstance(p, dict)
        or p.get("status") != "observed"
        or not record.get("geometry_visible")
    ):
        return False
    styles, texts, w = p.get("styles"), p.get("texts"), p.get("witness")
    if not styles or not texts or not isinstance(w, dict):
        return False
    changed = w.get("changed_pixels_by_grapheme")
    stable = w.get("restored_pixel_changes_by_grapheme")
    return (
        isinstance(changed, list)
        and isinstance(stable, list)
        and len(changed) == len(stable) == len(texts)
        and all(type(n) is int and n > 0 for n in changed)
        and all(type(n) is int and n == 0 for n in stable)
        and all(
            t.get("geometry_visible") is True
            and t.get("boxes")
            and type(t.get("style")) is int
            and 0 <= t["style"] < len(styles)
            for t in texts
        )
        and all(
            s.get("display") != "none"
            and s.get("visibility") == "visible"
            and s.get("ancestor_display_hidden") is False
            and s.get("ancestor_visibility_visible") is True
            and type(s.get("effective_opacity")) in (int, float)
            and 0 < s["effective_opacity"] <= 1
            and type(s.get("text_fill_alpha")) in (int, float)
            and 0 < s["text_fill_alpha"] <= 1
            for s in styles
        )
    )


def verify_paint_artifacts(folder, screen):
    """Validate actual witness files; a viewport hash alone is not a paint proof."""
    root = Path(folder).resolve()
    top = screen.get("paint_witness")
    if not isinstance(top, dict) or top.get("method") != METHOD:
        raise ValueError("No actual text-mask raster witness")
    if (screen.get("width"), screen.get("height"), screen.get("dpr")) != (1440, 900, 1) or type(
        top.get("dom_restored")
    ) is not bool:
        raise ValueError("Unsupported or malformed first-viewport optical record")

    def image(rel, digest, exact):
        if rel != exact or not isinstance(digest, str):
            raise ValueError("Wrong optical witness identity")
        f = root / rel
        if f.resolve() != f or not f.is_file():
            raise ValueError("Missing or linked optical witness")
        raw = f.read_bytes()
        if raw[:8] != b"\x89PNG\r\n\x1a\n" or sha256(raw).hexdigest() != digest:
            raise ValueError("Optical witness bytes differ")
        return rel

    files = [
        image(top.get("original_path"), top.get("original_sha256"), "first-screen.png"),
        image(top.get("restored_path"), top.get("restored_sha256"), "paint-witness/restored.png"),
    ]
    for index, card in enumerate(screen["cards"]):
        visible = set(card["visible_fields"])
        if visible - set(card["fields"]):
            raise ValueError("Unbound optical field in visible list")
        for field, record in card["fields"].items():
            if field not in (
                "kind",
                "judgment",
                "effect",
                "condition",
                "priority_reason",
                "cost",
                "quote",
            ):
                raise ValueError("Unexpected optical field")
            if record is None:
                if field in visible:
                    raise ValueError("Missing field cannot count as visible")
                continue
            p = record.get("paint")
            if (
                not isinstance(p, dict)
                or p.get("status") not in ("observed", "unobserved", "not_visible")
                or not p.get("reason")
            ):
                raise ValueError("Missing optical field state/reason")
            w = p.get("witness")
            if w is not None:
                files.append(
                    image(w.get("path"), w.get("sha256"), f"paint-witness/{index}-{field}.png")
                )
            proven = demonstrated(
                record, top["dom_restored"] and top["original_sha256"] == top["restored_sha256"]
            )
            if (
                (record.get("fully_visible") is True) != proven
                or (field in visible) != proven
                or (p["status"] == "observed") != proven
            ):
                raise ValueError("Field marked visible without complete optical witness")
    return {
        "method": METHOD,
        "original_sha256": top["original_sha256"],
        "restored_sha256": top["restored_sha256"],
        "dom_restored": top["dom_restored"],
        "files": files,
    }
