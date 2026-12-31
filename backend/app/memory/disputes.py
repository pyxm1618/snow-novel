"""Pair explicit opposite accounts only after scope, identity and retraction checks."""

import re
from collections import defaultdict

from .attribution import assertion_frame
from .boundaries import occurrence
from .local import CHANNEL, CONDITION, CONJECTURE, MODAL, NONACTUAL, QUESTION, SPEECH, event_at

DENIAL = re.compile(r"(?:并)?(?:没有|没|不曾|并未|从未|未曾|未|不)")
AFFIRMATION = re.compile(r"(?:已经|已|确实|亲耳|亲眼)*")
ACTIONS = {"heard", "witnessed", "read", "received", "knows"}


def action_key(row):
    """Compare a whole, direct assertion. Timing a report does not date its contents."""
    if (
        row["state"] not in ACTIONS | {"missed"}
        or row.get("source_modality")
        or row.get("qualification")
        or row.get("retracted")
        or row.get("counter")
        or row.get("modality", "fact") != "fact"
    ):
        return
    frame = assertion_frame(row)
    if not frame or not frame.endswith(("。", "！", "!")) or len(frame) > 900:
        return
    stamp, clause = event_at(frame[:-1].strip())
    actor = row["subject"]
    if not stamp or not clause.startswith(actor) or re.search("[，,；;。！？!?]", clause):
        return
    body = clause[len(actor) :]
    negative = row["state"] == "missed"
    qualifier = (DENIAL if negative else AFFIRMATION).match(body)
    if not qualifier or not (verb := CHANNEL.match(body, qualifier.end())):
        return
    if verb.lastgroup not in ACTIONS or (not negative and verb.lastgroup != row["state"]):
        return
    content = body[verb.end() :].removeprefix("了").removesuffix("了")
    if (
        not content
        or any(
            rule.search(content)
            for rule in (QUESTION, SPEECH, CONDITION, CONJECTURE, MODAL, NONACTUAL)
        )
        or re.search(r"是假|不实|被否认|又|再|才|随后|后来|之后|第二次|另[一封个]", content)
    ):
        return
    return actor, row["event_point"], verb[0], content


def whole_witness(row):
    evidence = row["evidence"][0]
    start = evidence["start"] - len(row["sentence_prefix"])
    text = assertion_frame(row)
    return dict(evidence, start=start, end=start + len(text), quote=text, context="")


def reconcile_disputes(lib, owners):
    """Require a unique event on each side. Neither account decides the other."""
    groups = defaultdict(list)
    dependent = defaultdict(list)
    for row in lib.rows:
        if row.get("delivery") == "letter":
            dependent[occurrence(row, "statement")].append(row)
        if row["kind"] != "knowledge" or row["source"] != "local" or not row.get("event_point"):
            continue
        if key := action_key(row):
            groups[key].append(row)
    for records in groups.values():
        # Verbatim repetitions retain separate coordinates. Different
        # accounts of repeated actions cannot identify a unique target.
        sides = {row["state"] == "missed": row for row in records}
        if len(sides) != 2 or len({assertion_frame(row) for row in records}) != 2:
            continue
        name = records[0]["subject"]
        owner = owners[lib.person(name)]
        if lib.bucket("person")[owner].get("ambiguous"):
            continue
        if any(re.search("同名|重名", r["evidence"][0].get("context", "")) for r in records):
            continue
        examples = {negative: whole_witness(row) for negative, row in sides.items()}
        for row in records:
            original = whole_witness(row)
            other = examples[row["state"] != "missed"]
            if row["state"] == "received":
                for letter in dependent.get(occurrence(row, "statement"), ()):
                    if letter["subject"] == name:
                        letter.pop("delivery")
                        letter["reason"] = "收件本身尚有反证，不能认定已接触信中内容。"
            row.update(
                state="uncertain",
                modality="uncertain",
                disputed=(records[0]["id"], row["state"] == "missed"),
                evidence=[original],
                counter=[other],
                summary=original["quote"],
                reason="同一时点的原文对这次接收有相反说法，是否为同一事件仍待核实。",
            )
