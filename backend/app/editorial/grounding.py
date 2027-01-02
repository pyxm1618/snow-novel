"""Re-establish each questioned claim's visible text and its own evidentiary links."""

from dataclasses import replace
from typing import Literal

from pydantic import Field, StrictBool

from .author_prose import UNSAFE, unsafe_prose
from .contracts import Contract, Index
from .first_read import Short
from .policy import ModelFailure, digest
from .proofs import clipped
from .verification import additional_text, fact_evidence, known_evidence, proposition, same_passage


class Link(Contract):
    index: Index
    claim_id: Short
    fact: Index | None
    relation: Literal["supports", "opposes", "unrelated", "uncertain"]
    changes_premise: StrictBool
    reason: Short


class Grounding(Contract):
    links: list[Link] = Field(max_length=100)


LINKS = """核查裁定中每条引文与每项所问主张的关系，不评作者态度。index 是引文编号，claim_id 限对应 eligible 中的原意见。
fact 是该主张涉及的原事实前提序号（从零开始），无事实前提才填 null。anchor_facts 与 anchors 逐条对应，只能使用该引文实际支持的前提。区分同名对象、不同时间、知情渠道和不同叙述层次。
逐引文区分支持、反驳、无关和不确定。只有原文在该处确实改变主张前提才标 changes_premise，并解释变化。引文边界、原有标点和未来计划不可作为新增事实。
一条引文可对应多项题目，仅列实际关联的关系。无法支持任何题目时返回 unrelated 或 uncertain。"""


def restrict_to_cut(scope, report, targets):
    """The visible prefix, even for withdrawing or defending a former statement."""
    cuts = []
    for target in targets:
        basis = report.get("basis", {}).get(target["id"])
        if not basis:
            raise ModelFailure("原判断缺少可核对的范围与命题，请重审后再裁定")
        if basis["extent"] == "first" and not basis.get("cut"):
            raise ModelFailure("原判断缺少封存截止，原判保留")
        if cut := basis.get("cut"):
            cuts.append(cut)
    if not cuts:
        return scope
    if any(cut != cuts[0] for cut in cuts):
        raise ModelFailure("所问意见的可见截止不同，请逐项复核")
    cut = cuts[0]
    row = scope.by_ref.get(cut["ref"])
    if not row or not row.start <= cut["start"] < cut["offset"] <= row.end:
        raise ModelFailure("无法定位已封存的原截止，原判保留")
    context = clipped(scope.context, row.index, cut["offset"])
    target = clipped(scope.target, row.index, cut["offset"])
    if not target:
        raise ModelFailure("原截止内没有已授权的目标正文")
    return replace(
        scope,
        context=context,
        target=target,
        by_ref={r.ref: r for r in context},
        lead=clipped(scope.lead, row.index, cut["offset"]),
        aliases={},
        anchors={},
    )


def in_scope(scope, ref):
    return any(
        row.chapter_id == ref["chapter_id"]
        and row.version == ref["version"]
        and row.paragraph_id == ref["paragraph_id"]
        and row.start <= ref["start"]
        and ref["end"] <= row.end
        for row in scope.context
    )


def references(item, basis):
    result = []
    for index, ref in enumerate(fact_evidence(item)):
        facts = [n for n, f in enumerate(basis["facts"]) if f["source"] == index]
        if facts or not basis["facts"]:
            result.append({"evidence": ref, "facts": facts})
    return result


def linked_replacement(opinion, previous, proof, anchors):
    if opinion.perspective != proof["perspective"] or proof.get("cut") != opinion.cut:
        return False
    if proof["extent"] == "first" and opinion.extent != "first":
        return False
    facts = [proposition(f) for f in proof["facts"]]
    if opinion.facts and facts:
        # The checked opposing value may be stated only in another scene.
        # Match the proposition (including time and channel), not its polarity.
        return any(proposition(f.model_dump()) in facts for f in opinion.facts)
    if not facts and previous["dimension"] != opinion.finding.dimension:
        return False
    return any(
        same_passage(e.model_dump(mode="json"), anchor)
        for e in opinion.finding.evidence
        for anchor in anchors
    )


def evidence_map(targets, report, independent, replacements):
    claims = {}
    other_facts = {}
    grounded = set()
    for item in targets:
        identity = item["id"]
        proof = report["basis"][identity]
        sources = references(item, proof)
        if independent:
            sources.extend(independent["matched"].get(identity, []))
        anchors = [entry["evidence"] for entry in sources]
        supporting = []
        other_facts[identity] = []
        for op in replacements:
            if not linked_replacement(op, item, proof, anchors):
                continue
            grounded.add(op.finding.id)
            if not proof["facts"]:
                supporting.extend(
                    e.model_dump(mode="json") for e in op.finding.evidence + op.finding.counter
                )
                continue
            # A correction may also introduce facts outside this claim. Only
            # the source of a matching proposition can supply a factual anchor.
            for fact in op.facts:
                ref = (op.finding.checked_support or op.finding.evidence[fact.source]).model_dump(
                    mode="json"
                )
                key = proposition(fact.model_dump())
                linked = [i for i, old in enumerate(proof["facts"]) if proposition(old) == key]
                if not linked:
                    other_facts[identity].append(ref)
                    continue
                supporting.append(ref)
                if not independent:
                    sources.append({"evidence": ref, "facts": linked})
        claims[identity] = {
            "judgment": item["judgment"],
            "perspective": proof["perspective"],
            "cut": proof.get("cut"),
            "facts": proof["facts"],
            "anchors": [entry["evidence"] for entry in sources],
            "anchor_facts": [entry["facts"] for entry in sources],
            "correction": supporting,
        }
    if len(grounded) != len(replacements):
        raise ModelFailure("改判候选没有对应原题的对象、时点和依据，原判保留")
    return claims, other_facts


def quoted_from(evidence, sources):
    return any(
        same_passage(evidence, source) and not additional_text(evidence, [source])
        for source in sources
    )


async def verify_ruling(
    session, report, targets, independent, ruling, support, replacements, lookup
):
    """Check individual citations, never the union of unrelated opinion anchors."""
    if not targets or not support:
        raise ModelFailure("裁定缺少同题的原判断或已核实原文")
    claims, other_facts = evidence_map(targets, report, independent, replacements)
    quotes = []
    for index, reference in enumerate(support):
        evidence = reference.model_dump(mode="json")
        retrieved = any(
            all(item[k] == evidence[k] for k in ("chapter_id", "version", "paragraph_id"))
            and item["start"] <= reference.start
            and item["end"] >= reference.end
            for item in lookup["selected"]
        )
        eligible = []
        for identity, claim in claims.items():
            anchors = claim["anchors"]
            if not independent and not claim["facts"]:
                anchors = anchors + claim["correction"]
            if any(same_passage(evidence, anchor) for anchor in anchors) and not additional_text(
                evidence, anchors
            ):
                eligible.append(identity)
            elif independent or quoted_from(evidence, other_facts[identity]):
                continue
            elif quoted_from(evidence, session.state["action"].get("evidence", [])) or (
                retrieved and ruling.basis == "new_text"
            ):
                # Author input and retrieval can nominate a new source, but
                # cannot override its known binding to a different fact.
                eligible.append(identity)
        if not eligible:
            raise ModelFailure("裁定引用的原文未关联所问命题，原判保留")
        quotes.append(
            {"index": index, "evidence": evidence, "eligible": eligible, "retrieved": retrieved}
        )
    result, receipt = await session.invoke(
        "ruling",
        "grounding",
        0,
        LINKS,
        {
            "claims": claims,
            "citations": quotes,
            "decision": ruling.decision,
            "basis": ruling.basis,
            "reason": ruling.reason,
        },
        Grounding,
    )
    await session.record(
        "seal",
        "ruling.grounding",
        {
            "stage": "ruling_grounding",
            "route": "ruling",
            "receipt": receipt["id"],
            "claims": list(claims),
            "raw_answer_hash": receipt["answer_hash"],
            "links": [
                {
                    "index": link.index,
                    "claim_id": link.claim_id if link.claim_id in claims else None,
                    "claim_id_hash": digest(link.claim_id),
                    "fact": link.fact,
                    "relation": link.relation,
                    "changes_premise": link.changes_premise,
                    "reason_hash": digest(link.reason),
                }
                for link in result.links
            ],
            "evidence": [q["evidence"] for q in quotes],
        },
    )
    seen = set()
    changed = set()
    for link in result.links:
        if link.index >= len(quotes) or link.claim_id not in quotes[link.index]["eligible"]:
            raise ModelFailure("裁定核验返回了原题范围以外的证据关系")
        claim = claims[link.claim_id]
        facts = claim["facts"]
        current = quotes[link.index]["evidence"]
        if unsafe_prose(link.reason, [current["quote"]]):
            raise ModelFailure(UNSAFE)
        cited = [
            indices
            for anchor, indices in zip(claim["anchors"], claim["anchor_facts"], strict=True)
            if same_passage(current, anchor)
        ]
        if facts and cited and not any(link.fact in indices for indices in cited):
            raise ModelFailure("裁定引文对应的是同一意见的另一项事实，原判保留")
        if (
            (link.fact is None and facts)
            or (link.fact is not None and link.fact >= len(facts))
            or link.relation not in {"supports", "opposes"}
        ):
            raise ModelFailure("裁定引文与所问前提的关系未核实，原判保留")
        key = (link.index, link.claim_id, link.fact)
        if key in seen:
            raise ModelFailure("重复的裁定核验记录")
        seen.add(key)
        if link.changes_premise:
            prior = next(f for f in targets if f["id"] == link.claim_id)
            if ruling.basis != "new_text" or additional_text(current, known_evidence(prior)):
                changed.add(link.claim_id)
    if {q[0] for q in seen} != set(range(len(quotes))) or {q[1] for q in seen} != set(claims):
        raise ModelFailure("裁定没有逐条核对每个引用与所问主张，原判保留")
    if ruling.decision == "uphold" and {
        link.claim_id for link in result.links if link.relation == "supports"
    } != set(claims):
        raise ModelFailure("所问主张只有反证，缺少维持原判的支持引文，本次裁定未生效")
    if (
        ruling.decision in {"modify", "withdraw"}
        and ruling.basis != "goal"
        and changed != set(claims)
    ):
        raise ModelFailure("原文不足以改变每项受影响的前提，原判保留")
    return set(claims) - {link.claim_id for link in result.links if link.relation == "opposes"}
