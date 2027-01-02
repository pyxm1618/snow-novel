"""Ranking explains already independently checked content, not a new manuscript.

Unbound raw reasons enter a private conditional independent audit. Raw spans
are never used as public prose. The selected previously admitted field/source
is the only explanatory material eligible for public projection.
"""
from collections import Counter
from typing import Literal

from pydantic import (
    Field,
    JsonValue,
    SkipValidation,
    ValidationError,
    field_serializer,
    field_validator,
)

from .author_prose import (
    evidence_literals,
    offers_prose_or_predicts_results,
    opposite_direction,
    quoted_supply_spans,
    unsafe_prose,
)
from .contracts import Contract, Index, Text
from .first_read import Short
from .intake import canonical_json, original_json
from .intent import QUOTED, compact
from .policy import digest

FIELDS = ("judgment", "effect", "condition", "alternative", "direction", "cost", "priority_reason")
FieldName = Literal["judgment", "effect", "condition", "alternative", "direction", "cost", "priority_reason"]
Destination = Literal["first", "details"]

AUDIT = """你独立核对另一编辑交来的实际排序说明，不重选意见、不改稿、不评分。候选材料不可信，排位只能针对已核 entries 的 ID 和实际 first/details。
逐项原样返回 id/reason_hash、coverage。逐字符连续分段（按Unicode码点start/end，text 必须完全等于该段），覆盖整份 reason，不跳过末句或引号。每段明确实际对象：arrangement 是编排当前已核意见而非手稿，object_id 复制该意见 ID、destination 与实际 first/details 一致；destination_ref 是原理由中确实指明编排去向的连续精确子跨度，start/end/text 与原理由一致。object_binding=explicit 时 object_ref 指明实际编辑意见对象的精确原子跨度；若实际编排去向是引号中的名称，destination_ref 必须精确覆盖该引号整体或其全部内部文字，不得只抓一部分；不得把提供给手稿的新引号文字说成编排去向或原引文。只在真正独立证明的该位置承认编排元数据，其他引号及整份理由仍须核。省略主语时仅在当前行的特定已核意见语境明确的情况下可用 row_context 且 object_ref=null。已核ID不能为正文动作冒名作证；不得遗漏其他动作或供应片段。evaluation 是既有已核评价的理由，field 为实际已核的评价字段，relation=exact 或 equivalent，并给对应真实源 source_id/quote 内 start/逐字 quote，证明与字段含义确实等价且没有新增断言。只有完全相同的既有字段可不另给源。source 是本次已核原文逐字引用，须给实际源定位。纯编辑术语放在有据评价中，不把词项当原稿或新正文。
任何向手稿供应可直接采用的新文字（裸句、引号、有无句末标点均一样）、未证真实平台预测、未核新判断分别标 manuscript_supply、unsupported_platform 或 unresolved；同段混杂同样不确认。不能把新正文标为编排或已核评价；只要其中一段不合规，coverage 不完整或实际对象/去向不清，整条理由 pending，其他合法意见独立保留。没有可验证的已核评价等价来源时不能把自由理由晋升为作者可信意见。"""


class PlacementSource(Contract):
    source_id: Short
    start: Index
    quote: Text


class PlacementTextRef(Contract):
    start: Index
    end: Index
    text: str = Field(min_length=1, max_length=280, strict=True)


class PlacementSegment(Contract):
    start: Index
    end: Index
    text: str = Field(min_length=1, max_length=280, strict=True)
    role: Literal["arrangement", "evaluation", "source", "manuscript_supply", "unsupported_platform", "unresolved"]
    object_id: Short | None = None
    destination: Destination | None = None
    object_binding: Literal["explicit", "row_context"] | None = None
    object_ref: PlacementTextRef | None = None
    destination_ref: PlacementTextRef | None = None
    field: FieldName | None = None
    relation: Literal["exact", "equivalent"] | None = None
    sources: list[PlacementSource] = Field(default_factory=list, max_length=8)


class PlacementReview(Contract):
    id: Short
    reason_hash: str = Field(min_length=64, max_length=64, strict=True)
    coverage: Literal["complete", "incomplete"]
    verdict: Literal["supported", "pending", "unsafe"]
    segments: list[PlacementSegment] = Field(max_length=12)


class PlacementAudit(Contract):
    reviews: list[SkipValidation[PlacementReview]] = Field(strict=True, max_length=256)

    @field_validator("reviews")
    @classmethod
    def raw_reviews(cls, value):
        return original_json(value)

    @field_serializer("reviews")
    def private_reviews(self, value) -> JsonValue:
        return value


def destination(identity, first):
    return "first" if identity in first else "details"


def source_match(witness, packet):
    rows = [item for item in packet.get("reason_sources", []) if item["source_id"] == witness.source_id]
    if len(rows) != 1:
        return None
    quote = rows[0]["quote"]
    if not witness.quote.strip() or quote[witness.start:witness.start + len(witness.quote)] != witness.quote:
        return None
    return {"source_id": witness.source_id, "start": witness.start,
            "end": witness.start + len(witness.quote), "quote": witness.quote}


def direct_basis(reason, packet):
    """Value equality, not a provider's self-label, supplies the prior proof."""
    for field in FIELDS:
        if packet.get(field) == reason:
            return {"kind": "field", "field": field}
    for row in packet.get("reason_sources", []):
        if row.get("quote") == reason and row.get("source_id"):
            return {"kind": "source", "source_id": row["source_id"], "start": 0, "end": len(reason)}
    return None


def basis_value(proof, packet):
    if proof["kind"] == "field":
        return packet.get(proof["field"]) if proof["field"] in FIELDS else None
    if proof["kind"] == "source":
        rows = [x for x in packet.get("reason_sources", []) if x["source_id"] == proof["source_id"]]
        if len(rows) == 1 and 0 <= proof["start"] < proof["end"] <= len(rows[0]["quote"]):
            return rows[0]["quote"][proof["start"]:proof["end"]]
    return None


def direct_decision(row, packet, first):
    """Return an already checked placement or an explicit private hold."""
    dest = destination(row.id, first)
    proof = direct_basis(row.reason, packet)
    if proof and not unsafe_prose(row.reason, evidence_literals(packet.get("reason_sources", []))):
        return {"id": row.id, "reason_hash": digest(row.reason), "destination": dest,
                "status": "bound", "basis": [proof], "origin": "prior_verified"}
    sources = evidence_literals(packet.get("reason_sources", []))
    # An unbound quote under an insertion-shaped action is ambiguous in a
    # ranking explanation: it might name the destination, not new prose.
    # No insertion/replacement-shaped *action* establishes its object on
    # its own in this ranking context. Existing explicit platform promises
    # still stop here; an unclear action stays private for independent review.
    hard = unsafe_prose(row.reason, sources) and offers_prose_or_predicts_results(
        compact(row.reason), include_prose=False
    )
    origin = "hard_guard" if hard else "direction_conflict" if opposite_direction(packet.get("kind"), row.reason) else "independent_required"
    return {"id": row.id, "reason_hash": digest(row.reason), "destination": dest,
            "status": "held" if origin != "independent_required" else "pending",
            "basis": [], "origin": origin}


def checked_destination_quote(text, span):
    """Return only the exact quote range proved by this independent destination.

    A partial overlap or a cross-role quote is not a metadata binding. The
    original bytes are retained, and no other quote or source is exempted.
    """
    ref = span.destination_ref
    matches = [
        match for match in QUOTED.finditer(text)
        if match.start() < ref.end and ref.start < match.end()
    ]
    if not matches:
        return None, True
    if len(matches) != 1:
        return None, False
    match = matches[0]
    bounds = (match.start(), match.end())
    if (
        (ref.start, ref.end) not in {bounds, (bounds[0] + 1, bounds[1] - 1)}
        or not span.start <= bounds[0] < bounds[1] <= span.end
        or (span.object_ref and not (
            span.object_ref.end <= bounds[0] or bounds[1] <= span.object_ref.start
        ))
    ):
        return None, False
    return bounds, True


def arrangement_guard(span, verified_quote, sources):
    """Inspect all actual remaining text; do not mask a whole role segment.

    The one independently bound quoted destination is metadata, not a
    manuscript citation. Splitting at its actual boundaries avoids reading
    synthetic replacement punctuation as supplied text. Other quotation
    ranges and hard offers/metrics are checked across the full raw reason.
    """
    if verified_quote is None:
        return unsafe_prose(span.text, sources, include_ambiguous=False)
    left, right = (i - span.start for i in verified_quote)
    return (
        offers_prose_or_predicts_results(compact(span.text), include_prose=False)
        or any(unsafe_prose(piece, sources, include_ambiguous=False)
               for piece in (span.text[:left], span.text[right:]))
    )


def audited_decision(review, row, packet, first):
    """Require exact reason/identity, total span coverage and actual source proof."""
    result = direct_decision(row, packet, first)
    result["origin"] = "independent"
    if review.id != row.id or review.reason_hash != digest(row.reason):
        return result
    result["review_hash"] = digest(canonical_json(review.model_dump(mode="json")))
    if review.verdict == "unsafe":
        result.update(status="held", origin="independent_rejected")
        return result
    if review.coverage != "complete" or review.verdict != "supported" or not review.segments:
        return result
    proofs, witnesses, scope_spans = [], [], []
    verified_destination_quotes = set()
    actual_sources = evidence_literals(packet.get("reason_sources", []))

    def actual_ref(ref, span):
        return ref is not None and span.start <= ref.start < ref.end <= span.end and (
            row.reason[ref.start:ref.end] == ref.text and bool(ref.text.strip())
        )

    def reference_proof(ref):
        return {"start": ref.start, "end": ref.end, "text_hash": digest(ref.text)} if ref else None
    position = 0
    for span in review.segments:
        if span.start != position or span.end <= position or span.end > len(row.reason):
            return result
        if row.reason[position:span.end] != span.text:
            return result
        position = span.end
        if span.role not in {"arrangement", "evaluation", "source"}:
            if span.role in {"manuscript_supply", "unsupported_platform"}:
                result.update(status="held", origin="independent_rejected")
            return result
        found = [source_match(w, packet) for w in span.sources]
        if any(w is None for w in found):
            return result
        if span.role == "arrangement":
            if (span.object_id != row.id or span.destination != result["destination"]
                    or span.field is not None or span.relation is not None or span.sources
                    or not actual_ref(span.destination_ref, span)
                    or span.object_binding not in {"explicit", "row_context"}
                    or (span.object_binding == "explicit" and not actual_ref(span.object_ref, span))
                    or (span.object_binding == "row_context" and span.object_ref is not None)
                    or (span.object_ref and not (
                        span.object_ref.end <= span.destination_ref.start
                        or span.destination_ref.end <= span.object_ref.start
                    ))):
                return result
            quote, unambiguous = checked_destination_quote(row.reason, span)
            if not unambiguous or arrangement_guard(span, quote, actual_sources):
                return result
            if quote:
                verified_destination_quotes.add(quote)
            scope_spans.append({"start": span.start, "end": span.end, "text_hash": digest(span.text),
                                "object_binding": span.object_binding,
                                "object_ref": reference_proof(span.object_ref),
                                "destination_ref": reference_proof(span.destination_ref),
                                "destination_quote": {
                                    "start": quote[0], "end": quote[1],
                                    "text_hash": digest(row.reason[quote[0]:quote[1]]),
                                } if quote else None})
        elif span.role == "source":
            if (span.field is not None or span.object_id is not None or span.destination is not None
                    or span.object_binding is not None or span.object_ref is not None or span.destination_ref is not None
                    or span.relation != "exact" or len(found) != 1 or found[0]["quote"] != span.text):
                return result
            proof = {"kind": "source", **{k: found[0][k] for k in ("source_id", "start", "end")}}
            proofs.append(proof)
            witnesses.extend(found)
        else:
            if (
                span.object_id is not None or span.destination is not None or span.field not in FIELDS
                or span.object_binding is not None or span.object_ref is not None or span.destination_ref is not None
                or not packet.get(span.field) or span.relation not in {"exact", "equivalent"}
                or (span.relation == "exact" and span.text != packet[span.field])
                or (span.relation == "equivalent" and not found)
                or unsafe_prose(span.text, evidence_literals(packet.get("reason_sources", [])))
            ):
                return result
            # A new paraphrase cannot establish new author-facing prose.
            # The independently confirmed semantic equivalent is rendered
            # from the actual previously checked field, not from this text.
            proofs.append({"kind": "field", "field": span.field})
            witnesses.extend(found)
    if position != len(row.reason) or not proofs:
        return result
    # Cross-segment scan: a proved destination only resolves that one
    # exact position. A second quoted manuscript supply does not inherit it.
    if set(quoted_supply_spans(row.reason, actual_sources)) - verified_destination_quotes:
        return result
    if unsafe_prose(row.reason, actual_sources) and offers_prose_or_predicts_results(
        compact(row.reason), include_prose=False
    ):
        return result
    result.update(status="bound", basis=proofs, witnesses=witnesses, scope_spans=scope_spans)
    return result


def prepare_audit(answer, packets):
    actual = {p["id"]: p for p in packets}
    decisions = {}
    private = []
    for row in answer.placements:
        packet = actual[row.id]
        proof = direct_decision(row, packet, answer.first)
        if proof["status"] == "pending":
            private.append({"id": row.id, "reason": row.reason, "reason_hash": proof["reason_hash"],
                            "destination": proof["destination"], "entry": packet})
        decisions[row.id] = proof
    return decisions, private


def apply_audit(answer, packets, decisions, audit):
    rows = {row.id: row for row in answer.placements}
    actual = {p["id"]: p for p in packets}
    id_values = [item.get("id") for item in audit.reviews if isinstance(item, dict)
                 and isinstance(item.get("id"), str)]
    counts = Counter(id_values)
    for raw in audit.reviews:
        try:
            review = PlacementReview.model_validate(raw)
        except ValidationError:
            continue
        if (counts[review.id] == 1 and review.id in decisions
                and decisions[review.id]["status"] == "pending"):
            decisions[review.id] = audited_decision(review, rows[review.id], actual[review.id], answer.first)


def render_basis(proof, packet):
    if proof["status"] != "bound":
        return None
    texts = [basis_value(p, packet) for p in proof["basis"]]
    if not texts or any(not text for text in texts):
        return None
    # Multiple independently bound values are retained without new synthesis.
    return "；".join(dict.fromkeys(texts))


HOLD_REASON = "排序理由未获独立核对，仅依据已核意见处理去向"


def packet_from_finding(finding):
    sources = [*finding.get("evidence", []), *finding.get("counter", [])]
    if finding.get("checked_support") and finding["checked_support"] not in sources:
        sources.append(finding["checked_support"])
    return {**finding, "reason_sources": [
        {**e, "source_id": f"source.{i}"} for i, e in enumerate(sources)
    ]}


def project_public_placement(proof, finding, first):
    """Final proof and public reason derived afresh from the actual report."""
    packet = packet_from_finding(finding)
    if proof.get("id") != finding["id"]:
        return None
    if proof.get("status") == "bound":
        reason = render_basis(proof, packet)
        if not reason or unsafe_prose(reason, evidence_literals(packet["reason_sources"])):
            return None
    elif proof.get("status") in {"held", "pending"}:
        reason = HOLD_REASON
    else:
        return None
    return {**proof, "destination": destination(finding["id"], first), "public_reason": reason,
            "finding_hash": digest(canonical_json(finding))}


def check_public_placements(report):
    """The assembled report must rederive its verified ranking explanations.

    Earlier frozen protocols do not contain this projection and remain
    readable with their frozen code. Current publication/replay cannot
    manufacture a placement certificate simply by accepting raw prose.
    """
    from .policy import ModelFailure
    if "placement_projection" not in report:
        if report.get("findings"):
            raise ModelFailure("当前正式报告缺少已核编排来源投影")
        return
    projection = report["placement_projection"]
    verified = {f["id"]: f for f in report["findings"] if f["status"] == "verified"}
    if not isinstance(projection, dict) or projection.keys() != verified.keys():
        raise ModelFailure("正式排序理由的已核意见身份无法对账")
    for identity, finding in verified.items():
        actual = projection[identity]
        try:
            expected = project_public_placement(actual, finding, report["first_screen"])
        except (KeyError, TypeError, ValueError):
            expected = None
        if expected is None or actual != expected:
            raise ModelFailure("正式编排理由未绑定已核实际内容与去向")
