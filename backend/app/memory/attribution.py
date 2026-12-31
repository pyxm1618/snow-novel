"""Qualify assertions on replay, including immutable observations from earlier readers."""

import re

from .local import (
    BOUNDARY,
    CHANNEL,
    CONDITION,
    CONJECTURE,
    DECIDE,
    EXECUTE,
    MODAL,
    NEGATION,
    POSSIBLE_COPY,
    QUESTION,
    REPORT,
    SPEECH,
    assertion_text,
    clause_status,
    indirect_report,
    names,
    object_assertion,
    object_modality,
    object_name,
    predicate_scope,
    reception_clauses,
    retraction_status,
)

LOCAL_NEGATIVE = re.compile(
    r"(?:并不|并未|没有|没|不曾|从未|尚未|未曾|未|不再|不)(?:亲眼|亲耳)?"
    r"(?=听|读|看见|看到|收到|知道|相信|认定|目睹|得知|察觉)"
)
PERCEIVED = {"read", "heard", "witnessed", "believed", "misbelief", "guess", "corrected", "knows"}


def framing(evidence, source):
    """Recover the local reporting clause around a short quote, never the next sentence."""
    quote = evidence["quote"]
    context = evidence.get("context") or quote
    left = min(evidence["start"], 100 if source == "model" else 60)
    if not context.startswith(quote, left):
        # A model window can start partway through the paragraph.
        left = context.find(quote)
        if left < 0 or context.find(quote, left + 1) >= 0:
            return "", quote, ""
    before = BOUNDARY.split(context[:left])[-1]
    after = BOUNDARY.split(context[left + len(quote) :], 1)[0]
    return before, quote, after


def following_text(row):
    # Existing immutable batches and short model quotes have a bounded
    # original context. A new, unrelated sentence does not cancel an event.
    e = row["evidence"][0]
    context = e.get("context", "")
    quote = e["quote"]
    left = min(e["start"], 100 if row["source"] == "model" else 60)
    if not context.startswith(quote, left):
        return ""
    tail = context[left + len(quote) :]
    if not BOUNDARY.search(quote):
        end = BOUNDARY.search(tail)
        if not end:
            return ""
        tail = tail[end.end() :]
    return tail


def retracted(row):
    if "retraction_version" in row:
        return row.get("retracted", False)
    return row.get("retracted") or bool(retraction_status(following_text(row)))


def assertion_frame(row):
    """Read the verified sentence including punctuation outside a short citation."""
    before, quote, after = framing(row["evidence"][0], row["source"])
    before = row.get("sentence_prefix", before)
    after = row.get("sentence_suffix", after)
    if before is None or after is None:
        return None
    return before + quote + after


def decision_status(text):
    predicate = DECIDE.search(text) or EXECUTE.search(text)
    if predicate:
        text = predicate_scope(text, predicate.start())
        for action in (predicate, EXECUTE.search(text, predicate.end())):
            if action and (mode := clause_status(text, action.start())):
                return mode, "原句有条件、愿望或反语，不能据此确认实际选择。"
    if NEGATION.search(text):
        return "negated", "原句含否定，未据此认定决定者或执行者。"
    lead = text[: predicate.start()] if predicate else text
    if (
        SPEECH.search(text)
        or indirect_report(lead)
        or re.search("说|转述|称是|告诉|断言|据报|冒称|回忆|记得|想起", lead)
    ):
        return "claim", "原句含传闻或说法，尚不能证明本人作出了选择。"
    if (
        MODAL.search(text)
        or CONJECTURE.search(text)
        or QUESTION.search(text)
        or re.search(r"(?:要求|打算让|请|希望|想让).{1,6}(?:" + DECIDE.pattern + ")", text)
    ):
        return "hypothesis", "原句涉及假设、意图或疑问，实际选择待核。"
    return None


def qualify_choice(row):
    status = None
    sentence = assertion_frame(row)
    for i, e in enumerate(row["evidence"]):
        text = sentence if not i else "".join(framing(e, row["source"]))
        if text is None:
            status = "uncertain", "缺少完整语境，无法确认这项选择。"
            break
        if not i:
            text = text[row.get("after_quotation", 0) :]
        if status := decision_status(assertion_text(text)):
            break
    if retracted(row):
        status = "negated", "紧随原句的更正指向前述说法，实际决定者待核。"
    elif row.get("source_modality"):
        status = row["source_modality"], "引文属于另一层陈述，暂不能确认实际选择。"
    elif row.get("qualification"):
        status = row["qualification"], "紧随原句的补充表明这项决定尚待核实。"
    if not status:
        if (
            row["source"] == "local"
            and row.get("state") in {"mention", "uncertain"}
            and (row.get("after_quotation") or assertion_text(sentence) != sentence)
        ):
            row = dict(row, state="appearance")
        modality = row.get("modality", "uncertain" if row["source"] == "model" else "fact")
        if modality != "fact" or row.get("state") in {"uncertain", "mention", "claim", "negated"}:
            status = (
                modality if modality != "fact" else "uncertain",
                "现有依据不足以确认实际选择。",
            )
        else:
            return row
    # Preserve the scene, candidate participants and verbatim evidence for
    # inspection. Only the attribution of a real decision is withdrawn.
    people = list(dict.fromkeys([*row.get("people", []), row.get("decider"), row.get("executor")]))
    return dict(
        row,
        state="mention" if status[0] == "claim" else "uncertain",
        modality=status[0],
        reason=status[1],
        people=[p for p in people if p],
        decider="",
        executor="",
        summary=row["evidence"][0]["quote"],
    )


def qualify_dispatch(row):
    from .actors import MESSAGE

    frame = assertion_frame(row)
    quote = row["evidence"][0]["quote"]
    method = row.get("channel") or ""
    if not method or method not in quote:
        return dict(row, state="uncertain", reason="原文缺少可定位的送出动作。")
    prefix, _, tail = quote.partition(method)
    intent = prefix.partition(row["subject"])[2]
    # 请 in 邀请函 and a delivered 命令 are part of the object. A request
    # or command before 把/将 still qualifies the sender's action.
    obj = re.search(r"[把将](.+)", intent)
    if obj and MESSAGE.fullmatch(obj[1]):
        intent = intent[: obj.start()]
    # The established "写信：…" channel describes a written communication.
    # Drafting alone, especially an unsent draft, cannot prove dispatch.
    draft = method == "写信" and (
        not tail.startswith(("：", ":"))
        or re.search(r"(?:没|未|不).{0,3}(?:寄|发|送)", frame or "")
    )
    if (
        not frame
        or draft
        or row.get("source_modality")
        or row.get("qualification")
        or retracted(row)
        or any(rule.search(frame[: frame.find(method)]) for rule in (REPORT, CONDITION, CONJECTURE))
        or QUESTION.search(frame)
        or re.search(
            r"想|欲|拟|要|准备|计划|打算|假装|否认|称|没|未|不|可能|让|请|命令|决定|试图|被|"
            r"预计|预定|希望|愿意|或许|也许|怕|会|将$",
            intent,
        )
        or re.search(r"是假的|遭否认|不属实|并没有寄|并未寄", frame)
    ):
        return dict(row, state="uncertain", reason="原文不足以确认消息已经送出。")
    return row


def qualify_knowledge(row):
    if row.get("state") == "sent" and row["source"] == "local":
        return qualify_dispatch(row)
    # Receiving an item needs the same source checks as reading one. It
    # still does not grant the recipient access to its contents in role search.
    reception = row.get("state") == "received"
    if not reception and row.get("state") not in PERCEIVED:
        return row
    before, quote, after = framing(row["evidence"][0], row["source"])
    before = row.get("sentence_prefix", before)
    after = row.get("sentence_suffix", after)
    if before is None or after is None:
        return dict(row, state="uncertain", reason="缺少完整语境，无法判断这句话的适用条件。")
    assertion = assertion_text(before + quote + after)
    subject = row["subject"]
    # Old local indexes and model excerpts can span two different recipients.
    # Only a contiguous, uniquely attributable clause can reach the role.
    clauses = list(reception_clauses(quote))
    # A locally bound visual identification or retrospective has one holder.
    # Its second clause supplies the predicate and must remain attached.
    if len(clauses) > 1 and not (
        row["source"] == "local" and row.get("delivery") in {"guess", "witnessed"}
    ):
        matches = [(l, r) for l, r in clauses if subject in quote[l:r]]
        if len(matches) != 1:
            return dict(row, state="uncertain", reason="复句中无法确定消息的持有者。")
        left, right = matches[0]
        before += quote[:left]
        quote = quote[left:right]
        e = row["evidence"][0]
        witness = dict(e, start=e["start"] + left, end=e["start"] + right, quote=quote)
        row = dict(row, evidence=[witness, *row["evidence"][1:]], summary=quote)
    after = assertion[len(before) + len(quote) :]
    # A new recipient's question does not make an earlier observation
    # hypothetical. Keep the common reporting/conditional prefix.
    if after.startswith(("，", ",")) and names(after) and CHANNEL.search(after):
        assertion = before + quote
        after = ""
    if before.endswith(("而", "但", "却", "然而", "但是", "同时", "随后", "，", ",", "并且")):
        # A preceding recipient may have missed a message independently.
        # Remove only that local negation, never a reporting or conditional
        # frame governing all the recipients in the same sentence.
        before = LOCAL_NEGATIVE.sub("", before)
    location = quote.find(subject)
    start = location + len(subject) if location != -1 else 0
    verb = CHANNEL.search(quote, start)
    prefix = before + quote[: verb.start() if verb else start]
    prefix = prefix[row.get("after_quotation", 0) :]
    intent = quote[start : verb.start()] if verb else ""
    if re.search("计划|准备|打算|预定|希望|预计|可能|也许|或许|将会", prefix) or re.search(
        "[想欲要将会](?=[在于第]|$)", intent
    ):
        return dict(
            row,
            state="uncertain",
            modality="hypothesis",
            reason="只写到计划或推测，尚不能确认消息已送达或本人已获知。",
        )
    if verb and verb.lastgroup == "withdrawn":
        return dict(row, state="withdrawn", channel=verb[0], reason="原文写明信念已改变。")
    if row.get("source_modality"):
        return dict(
            row,
            state="uncertain",
            modality=row["source_modality"],
            reason="引述内容不足以证明本人已接收消息。",
        )
    if retracted(row) or row.get("qualification"):
        return dict(
            row,
            state="uncertain",
            modality="negated" if retracted(row) else row["qualification"],
            reason="后续原文对这条说法作了更正或限定，暂不能确认本人已获知。",
        )
    if verb and (mode := clause_status(assertion, len(before) + verb.start())):
        return dict(
            row,
            state="uncertain",
            modality=mode,
            reason="原句有条件、愿望或反语，不能确认本人已获知。",
        )
    if QUESTION.search(assertion):
        return dict(
            row,
            state="uncertain",
            modality="hypothesis",
            reason="原句在发问，尚不能证明本人已获知。",
            summary=quote,
        )
    # The contents may themselves describe a rumour or an untrue belief.
    # Check the asserted reception, not whether the contents are true.
    if (
        SPEECH.search(prefix)
        or NEGATION.search(prefix)
        or MODAL.search(prefix)
        or CONJECTURE.search(prefix)
        or CONDITION.search(prefix)
        or re.search("纯属|只是|全是|谣言|谎言|流言|讹传", after)
        and REPORT.search(after)
        or re.search("遭否认|被否认|不属实|是假的", after)
        or prefix.endswith(("不", "未", "没", "不再", "不曾", "不肯", "拒绝"))
        or (
            verb
            and verb.lastgroup not in PERCEIVED
            and not (reception and verb.lastgroup == "received")
        )
        or row.get("modality") in {"negated", "hypothesis", "claim"}
    ):
        return dict(row, state="uncertain", reason="获知这一说法的渠道或真实性待核。")
    return row


def qualify_object(row):
    if row["source"] == "local":
        row = dict(row, name=object_name(row["name"]))
    quote = row["evidence"][0]["quote"]
    sentence = assertion_frame(row)
    if retracted(row):
        reason = "后续原文明示撤回这条说法，物件状态仍待核。"
        modality = "negated"
    elif sentence is None:
        reason = "引文缺少完整语境，暂不能确认物件状态。"
        modality = "uncertain"
    else:
        assertion = object_assertion(sentence[row.get("after_quotation", 0) :], row["name"])
        modality = (
            row.get("source_modality")
            or object_modality(assertion, row["name"])
            or row.get("qualification")
        )
        if not modality:
            # A legacy local reader may have counted an appended affirmation
            # as a hedge. Do not upgrade an independent model judgement.
            if (
                row["source"] == "local"
                and assertion != sentence
                and row.get("modality") in {"uncertain", "negated", "claim", "hypothesis"}
                and not POSSIBLE_COPY.search(assertion)
            ):
                return dict(row, modality="fact")
            return row
        reason = {
            "hypothesis": "原文涉及疑问、愿望、想象或条件，暂不能确认物件状态。",
            "negated": "原文否定了这项说法，物件状态仍待核。",
            "claim": "原句属于引文、转述或传闻，物件状态仍待核。",
            "uncertain": "原句含回忆或其他限定，暂不能确认物件状态。",
        }[modality]
    return dict(row, modality=modality, state="待核", reason=reason, summary=quote)


def qualify(row):
    if row.get("retracted"):
        # Older batches attached a counter even when the correction itself
        # was denied. Keep other witnesses and leave the saved row intact.
        counters = row.get("counter", [])
        valid = [e for e in counters if retraction_status(e["quote"]) is not False]
        if counters:
            row = dict(
                row, counter=valid, retracted=any(retraction_status(e["quote"]) for e in valid)
            )
    if row["kind"] == "choice":
        return qualify_choice(row)
    if row["kind"] == "knowledge":
        result = qualify_knowledge(row)
        if result["state"] == "uncertain" and result["source"] == "model":
            return dict(
                result,
                summary=result["evidence"][0]["quote"],
                modality="uncertain"
                if result.get("modality") == "fact"
                else result.get("modality", "uncertain"),
            )
        return result
    if row["kind"] == "object":
        return qualify_object(row)
    if row["kind"] == "thread" and row.get("state") != "mention":
        sentence = assertion_frame(row)
        text = assertion_text(sentence[row.get("after_quotation", 0) :]) if sentence else ""
        modality = row.get("source_modality") or row.get("qualification")
        if retracted(row):
            modality = "negated"
        elif not text:
            modality = "uncertain"
        elif QUESTION.search(text):
            modality = "hypothesis"
        elif not modality:
            if SPEECH.search(text) or indirect_report(text.partition(row["name"])[0]):
                modality = "claim"
            elif NEGATION.search(text) or re.search(
                r"(?:未|不再|不|没)(?:恢复|重启|继续|暂停|开始|暂缓)", text
            ):
                modality = "negated"
            elif MODAL.search(text) or CONDITION.search(text) or CONJECTURE.search(text):
                modality = "hypothesis"
            elif row.get("modality") in {"claim", "negated", "hypothesis"}:
                modality = row["modality"]
        if modality:
            return dict(
                row,
                state="mention",
                modality=modality,
                summary=row["evidence"][0]["quote"],
                reason="只定位到说法，暂停或推进尚未证实。",
            )
    if (
        row["kind"] == "alias"
        and row.get("state") == "explicit"
        and (
            retracted(row)
            or any(REPORT.search("".join(framing(e, row["source"]))) for e in row["evidence"])
        )
    ):
        return dict(row, state="candidate")
    return row
