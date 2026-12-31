"""Bind short adjacent pieces of narration to a speaker or an actual recipient."""

import re
from itertools import chain, pairwise

from .actors import CONFRONT, NAME, SKIP, plausible_actor
from .local import (
    CONDITION,
    CONJECTURE,
    MODAL,
    NEGATION,
    NONACTUAL,
    REPORT,
    anchor,
    complete_frame,
    day_number,
    followup_status,
)
from .movement import ACCESS
from .sources import PAIRS

# Keep calendar expressions verbatim. Only an explicit numbered story day orders a search.
TIME = re.compile(
    r"(?:(?:[一二三四五六七八九十0-9]+月)?初[一二三四五六七八九十]|第[一二三四五六七八九十百零两0-9]+[日天])"
    r"(?:一早|清晨|早晨|上午|下午|晚上|深夜|[子丑寅卯辰巳午未申酉戌亥]时)?(?=[，,。])"
)
INVALID = re.compile(
    r"^(?:今夜|近日|昨日|前日|翌日|次日|后来|过后|翌晨|清晨|此时|昨夜|明夜|明年|明早|今早|明天|那晚|随后)"
    r"|与|和|及|或者|有人|别人|旁人|据|若|假设|否认|不|未|没|声称|说|传|[他她我你]|或将|想象|声言|假装|佯装|仿佛|错听|似乎"
)
SPEAKER = re.compile(
    rf"(?:^|(?<=[。！？”」]))(?P<who>{NAME})(?:"
    r"(?:低声|轻声|大声|开口)?(?:说|喊|答|问|叫)(?:道)?[：:，,]?"
    r"|(?:站在[他她]?(?:的)?(?:身后|身边|面前|身旁)[，,])?(?:抬手|伸手)?指(?:向|着)[\u3400-\u9fff]{1,12}[，,])"
    r'(?P<open>[“「"])(?P<words>[^“”「」‘’『』"\n]{1,200})(?P<close>[”」"])\s*$'
)
HEARING = re.compile(
    rf"(?P<who>{NAME})(?:亲耳)?(?:听得(?:清楚|明白|分明|真切|一清二楚|清清楚楚)|听清了每个字|全都听见了)[。！]"
)
LETTER = re.compile(
    rf"(?P<who>{NAME})收到(?:了)?(?:一封)?(?P<origin>(?:模仿|仿照|仿冒|模写){NAME}的?(?:笔迹|字迹)的|伪造的?|假)?信[。！]"
    r"信[里中](?:只?有[一二三四五六七八九十0-9]+个?字|写着|写道)[：:，,]?"
    r'(?P<open>[“「"]?)(?P<words>[\u3400-\u9fff]{1,8}?(?:藏|就)?在(?P<place>[\u3400-\u9fff]{2,10}))[。！](?P<close>[”」"]?)\s*$'
)
RESPONSE = re.compile(
    rf"(?P<actor>[他她]|{NAME})(?:"
    rf"(?:从没|从来没有|从未|不曾)(?:怀)?疑过{NAME}的(?:笔迹|字迹)"
    r"|(?:误信了?|相信了?|轻信了?|深信)(?:这封)?信(?:中|里)?(?:的)?(?:话|内容|消息|说法)?"
    r")[。！](?P<action>(?:[^。！？，,]{0,12}(?:来不及|顾不上|顾不得)[^。！？，,]{1,8}[，,])?(?:于是|当即|随后|立刻|立即|匆匆)?"
    r"(?:带(?:了|着)?[一二三四五六七八九十两几0-9]+(?:名|个)?人)?(?:便|就|直)?"
    r"(?:前往|赶往|奔向|赶到|去了|往)(?P<place>[\u3400-\u9fff]{2,10}?)(?:去|赶去)?[。！])"
)
DECLARATION = re.compile(
    r'(?P<open>[“「"])(?P<words>[^“”「」"？?]{0,80}我(?:早|早就|就|已经|已|早已)?知道[^“”「」"？?]{0,40}[。！])(?P<close>[”」"])$'
)
GUESS = re.compile(
    rf"(?:^|(?<=[。！]))(?P<who>{NAME})(?:这|那)(?:一)?句(?:话)?(?:其实|原来|本来)?(?:是|只是|全是)(?:猜|蒙|瞎猜|瞎蒙)的[。！]"
)
PROBE = re.compile(
    r"[^。！？]{0,36}[，,](?P<who>[他她])(?P<action>[^。！？，,]{0,32})[，,](?:打算|准备|想)(?:诈|试探|套)[他她](?:一下|的话)?[。！]"
)
REACTION = re.compile(
    rf"^(?P<who>{NAME})(?:没有|并未|没)?(?:抬头|作声|出声|回答|开口|说话|点头|摇头|回应)(?:[，,][^。！？]{{1,25}})?[。！]$"
)
DENIAL = re.compile(
    r'(?P<open>[“「"])(?P<words>我(?:哪|哪会|怎么会|怎会|不|并不|真的不)知道[^“”「」"。！？]{0,45}[。！？])(?P<close>[”」"])'
    r"[他她](?:决定|决意|打定主意)(?:替[\u3400-\u9fff]{1,5})?(?:守住|保守|隐瞒)(?:这个|那个|这件|那件)?(?:秘密|真相|实情|事)[。！]"
)


def actor(label):
    return plausible_actor(label) and not (
        SKIP.match(label) or INVALID.search(label) or qualified(label)
    )


def qualified(text):
    return any(
        rule.search(text) for rule in (CONDITION, CONJECTURE, MODAL, NEGATION, NONACTUAL, REPORT)
    )


def dated(text):
    match = TIME.match(text)
    if not match:
        return 0, {}
    stamp = {"story_time": match[0]}
    if (number := day_number(match[0])) is not None:
        stamp["story_order"] = number
    return match.end() + 1, stamp


def recognition(text, start):
    """A solitary, uninterrupted visual identification, independent of any later carrying."""
    if "认出" not in text and "辨认" not in text and "认得" not in text:
        return
    first = text.find("。", start)
    second = text.find("。", first + 1)
    if first < 0 or second < 0:
        return
    match = ACCESS.match(text, max(0, start - 1), second + 1)
    if not match or not actor(match["actor"]) or qualified(match[0]):
        return
    subject = match.start("who")
    # No semantic alias from the container or the carried object's short name.
    # Both predicates must describe this person's own perception.
    if not re.fullmatch(
        r"[他她](?:看清|看见|看到|瞧见|瞧清)了?[\u3400-\u9fff]{2,18}[，,]"
        r"(?:认出|认得|辨认出)了?[\u3400-\u9fff]{1,12}。",
        text[subject : second + 1],
    ) or re.search(
        r"不|未|错认|误认|竟是|其实|原来|但|却|仿品|赝品|别人|[他她]", text[subject + 1 : second]
    ):
        return
    return match["actor"], subject, second + 1


def limited_reception(text, end, who):
    """A direct qualification of this reception defeats an unqualified delivery."""
    after = text[end : end + 90]
    if followup_status(after) in {"negated", "claim", "hypothesis"}:
        return True
    return re.match(
        rf"(?:但|然而|实际上|其实|不过|事实上|原来|可|只是)[，,]?(?:[他她]|{who})?"
        r"(?:早就|早已|根本|压根|也|并|却|其实|仍然|从未|并未|只是|只|仅)*(?:没听|不信|没信|听错|识破|看穿|听到|听清|听见|听漏|怀疑|不曾相信|并不相信)",
        after,
    )


def letter_response(prev, previous_start, text):
    """Trust alone is insufficient. Require movement towards the stated destination."""
    if (
        (letter := LETTER.match(prev, previous_start))
        and PAIRS.get(letter["open"], "") == letter["close"]
        and actor(letter["who"])
        and not qualified(letter["words"])
        and not re.search(
            "或|不|未|没|非|应该|大概|恐怕|难道|是否|会|若|据|错传|都说", letter["words"]
        )
        and (reaction := RESPONSE.match(text))
        and reaction["actor"] in ("他", "她", letter["who"])
        and letter["place"].endswith(reaction["place"])
        and not qualified(reaction["action"])
        and not re.search("他|她|虽然|换人|交给|让|叫|命令", reaction["action"])
        and not limited_reception(text, reaction.end(), letter["who"])
        and not any(mark in reaction[0] for mark in "“”「」")
    ):
        return letter, reaction


def apparent_speaker(prev, text, following):
    """Two matching references to the interlocutor support only a candidate attribution."""
    if (
        (claim := DECLARATION.fullmatch(text))
        and PAIRS[claim["open"]] == claim["close"]
        and (lead := CONFRONT.search(prev))
        and actor(lead["who"])
        and actor(lead["other"])
        and lead["who"] != lead["other"]
        and not qualified(prev)
        and not qualified(claim["words"])
        and (look := re.match(r"[他她](?:盯着|看着|凝视着|望着)" + lead["other"], following))
    ):
        return lead, claim, look


def record(i, who, state, method, evidence, summary, **fields):
    return dict(
        kind="knowledge",
        position=i,
        subject=who,
        name=who + "·" + method,
        channel=method,
        state=state,
        summary=summary,
        evidence=evidence,
        **fields,
    )


def linked_observations(chapter, source):
    """Only fresh, visible paragraphs. Never borrow a neighbouring chapter or plan."""
    paragraphs = chapter["paragraphs"]

    def witness(i, match, group=0):
        return anchor(chapter, paragraphs[i], *match.span(group), context=False)

    # Stream each paragraph once. Blank and oversized paragraphs break adjacency.
    text = ""
    for i, (para, following) in enumerate(pairwise(chain(paragraphs, (None,)))):
        prev, text = text, para["text"]
        if not text or len(text) > 900 or text.isspace():
            text = ""
            continue
        start, stamp = dated(text)
        previous_start, previous_stamp = dated(prev)

        if seen := recognition(text, start):
            who, observation, end = seen
            yield record(
                i,
                who,
                "witnessed",
                "亲自辨认",
                [
                    anchor(chapter, para, start, end, context=False),
                    anchor(chapter, para, observation, end, context=False),
                ],
                f"{who}独自到场并辨认了眼前物件。",
                delivery="witnessed",
                reason="据本人察看和辨认动作记录，不据此推定物件全称、真伪或旁人知情。",
                **stamp,
            )

        # Hearing is asserted by the listener's clause. Only the enclosed words are
        # delivered. A pointing gesture is available to the author, not proof of sight.
        if (
            (heard := HEARING.match(text, start))
            and (spoken := SPEAKER.search(prev))
            and PAIRS[spoken["open"]] == spoken["close"]
            and actor(heard["who"])
            and actor(spoken["who"])
            and heard["who"] != spoken["who"]
            and not qualified(prev[: spoken.start("open")])
            and not limited_reception(text, heard.end(), heard["who"])
            and not source(i - 1, spoken.start("who"), prev[: spoken.start("who")])
        ):
            yield record(
                i,
                heard["who"],
                "heard",
                "听清原话",
                [witness(i, heard), witness(i - 1, spoken, "words"), witness(i - 1, spoken)],
                f"{heard['who']}听清了{spoken['who']}的话：“{spoken['words']}”",
                delivery="heard",
                reason="有明确听清的原句。只证明听到，不能证明内容属实或听者已相信。",
                **stamp,
            )

        if (
            prev
            and (message := letter_response(prev, previous_start, text))
            and not source(i, 0, "")
        ):
            letter, reaction = message
            who = letter["who"]
            forged = bool(letter["origin"])
            yield record(
                i - 1,
                who,
                "uncertain",
                "疑似误信" if forged else "疑似采信",
                [witness(i - 1, letter), witness(i - 1, letter, "words"), witness(i, reaction)],
                f"{who}可能采信了信中所述“{letter['words']}”。",
                delivery="letter",
                modality="uncertain",
                reason=("信件来源有伪造迹象。" if forged else "")
                + "结合信任表述和随后去向推测，不能据此确认已读、完全相信或内容属实。",
                **previous_stamp,
            )

        if (
            following is not None
            and len(following["text"]) <= 900
            and (exchange := apparent_speaker(prev, text, following["text"]))
            and not source(i + 1, 0, "")
        ):
            lead, claim, look = exchange
            yield record(
                i - 1,
                lead["who"],
                "claim",
                "对外声称",
                [witness(i - 1, lead), witness(i, claim), witness(i + 1, look)],
                f"{lead['who']}可能在对话中声称：“{claim['words']}”",
                modality="uncertain",
                reason="据前后动作推测说话人，称自己知道不等于已知情。",
                **previous_stamp,
            )

        if (
            (guess := GUESS.search(text))
            and actor(guess["who"])
            and not qualified(text[: guess.start()])
        ):
            who = guess["who"]
            yield record(
                i,
                who,
                "guess",
                "回述猜测",
                [witness(i, guess)],
                guess[0],
                delivery="guess",
                **stamp,
            )
            if (
                (probe := PROBE.match(text, guess.end()))
                and not qualified(probe["action"])
                and not source(i, probe.start(), "")
            ):
                yield record(
                    i,
                    who,
                    "probe",
                    "试探意图",
                    [witness(i, probe), witness(i, guess)],
                    f"{who}可能打算试探对方。",
                    modality="uncertain",
                    reason="根据紧邻的猜测和试探意图推测，尚不能确认具体所指或试探结果。",
                    **stamp,
                )

        if (
            (denial := DENIAL.match(text))
            and PAIRS[denial["open"]] == denial["close"]
            and (lead := REACTION.fullmatch(prev))
            and actor(lead["who"])
            and not re.search(r"[他她]|与|和|、", prev)
            and not source(i, denial.end() - 1, "")
        ):
            yield record(
                i - 1,
                lead["who"],
                "claim",
                "否认与隐瞒",
                [witness(i - 1, lead), witness(i, denial)],
                f"{lead['who']}可能对外否认知情并有意隐瞒。",
                modality="uncertain",
                reason="对话后写明保密意图。说话人据相邻动作推测，否认不证明本人不知。",
            )


def contextual_knowledge(chapter, indexes):
    """Apply ordinary source, quotation and withdrawal checks before exposing messages."""
    for item in linked_observations(chapter, indexes[1]):
        complete_frame(item, chapter, indexes)
        if item.get("source_modality") or item.get("retracted") or item.get("qualification"):
            item.update(
                state="uncertain",
                summary=item["evidence"][0]["quote"],
                reason="原句有引述、撤回或其他限定，归属待核。",
            )
            item.pop("delivery", None)
        yield item
