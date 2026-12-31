"""Conservative, free candidates. Ambiguous prose is left for a licensed close reading."""

import re
from functools import lru_cache
from uuid import UUID

from app.editorial.policy import digest

from . import movement, objects
from .actors import (
    DISPATCH,
    INTRODUCED,
    LEAD,
    MESSAGE,
    NAME,
    NON_SUBJECT,
    PERSON,
    RELATION,
    SKIP,
    TRANSITION,
    VISIBILITY,
    actor_span,
    plausible_actor,
    stopped_person,
)
from .event_time import DAY, STORY_LEAD, day_number, time_key
from .nicknames import childhood_alias
from .sources import CONTENT_LEAD, END_QUOTE, source_index
from .store import Extraction


def anchor(chapter, para, start, end, *, context=True):
    text = para["text"]
    if not 0 <= start < end <= len(text):
        raise ValueError("引文不在已读段落内")
    return {
        "chapter_id": chapter["id"],
        "version": chapter["version"],
        "paragraph_id": para["id"],
        "start": start,
        "end": end,
        "quote": text[start:end],
        "context": text[max(0, start - 60) : end + 60] if context else "",
    }


ALIAS = re.compile(
    LEAD
    + rf"({NAME})[，, ]?(?:的)?(本名|原名|真名|化名|又名|别名|绰号|人称|也叫|又称|就是)(?:叫|是|为)?[“「]?({NAME})(?=[”」，、。！？；\s]|$)"
)
MENTION = re.compile(rf"(?:提到|谈起|说起|想起|回忆起|听说|提起|记得)({NAME})(?=[，。！？、；]|$)")
RECALL = re.compile(r"回忆|想起|当初|当年|记得|忆起|那时|曾经|昔日|往日")
REPORT = re.compile(
    r"谎称|骗称|假称|声称|宣称|自称|撒谎|说谎|谎报|谣传|误传|道听途说|听闻|传闻|谣言|流言|传言|传说|风传|相传|据[说传称闻]|听说|编造|捏造|造谣|诬称|假话|谎话|谎言|杜撰|瞎编|无稽之谈"
)
LAYOUT = r"\s\u200b\u200c\u200d\u2060\ufeff"
CONTENT = re.compile(rf"[^{LAYOUT}]")
RETRACTION_VERSION = 9
RECENT = r"(?:刚才|方才|刚刚)"
# Match the referent and its own predicate, not a falsehood attributed to
# some other noun later in the sentence.
REFERENCE = re.compile(
    rf"(?:我{RECENT}|{RECENT}我?)(?:说|写|讲)的"
    rf"|(?:前|上)一?句话?|(?:以上|上述|前述|{RECENT}|前面|上面)的?内容"
    rf"|(?:这|那|此|以上|上述|前述|{RECENT}|先前|前面|上面|上)"
    r"(?:的)?(?:这|那)?(?:一切|些话|一?番话|一?段话|一?句话?|话|言|件事|个说法|种说法|一说法|种传闻|个消息|则消息|说法|所言|故事|消息)?"
)
WITHDRAWAL = re.compile(
    r"(?:我|他|她|作者)?(?:撤回|收回|纠正|更正)(?:刚才|方才|上述|前述|上|前面|前)?"
    r"的?(?:这|那)?(?:一?句(?:话)?|话|说法|一?番话|一?段话|所言)"
)
SELF_CORRECTION = re.compile(
    rf"(?:我{RECENT}|{RECENT}我)(?:故意|不小心)?"
    r"(?P<denial>没有|没|并未|不曾)?(?:(?:正在|在)?(?:撒|说)了?谎|(?:写|说|记|抄)错了?)"
)
INTRO = re.compile(
    r"(?:其实|事实上|实际上|说实话|说到底|原来|然而|可是|不过|但(?:是)?|只可惜|更正一下|后来才知道)[，,：:]*"
)
OPERATOR = re.compile(
    r"(?P<uncertain>可能|或许|也许|恐怕|大概|未必|不一定|难道|莫非|究竟|到底|是否|是不是|会不会|会|如果|假如)"
    r"|(?P<negative>并非|不是|不曾|没有|算不上|并未|未|非|不(?!过))"
    r"|(?:一点儿?[也都](?=不|没|未|非)|当然|其实|原来|显然|完全|截然|恰好|根本|确实|果然|的确|当真|从来|绝对|只不过|不过|已经|已被证实|"
    r"只是|仅仅|仅|纯属|实属|全|都|均|只|却|并|绝|决|已|也|还|仍|是|乃|系|实为|为|属(?!实))"
)
# A classifier can appear with or without an explicit numeral, on either
# side of a relative clause. It carries no information about truth.
CLASSIFIER = r"(?:一?[派句个场则种番段])?"
FALSE_NOUN = r"(?:谎(?:话|言)?|假话|假消息|无稽之谈)"
PREDICATE = re.compile(
    r"(?P<true>真(?:的|话|实的?)?|实话|事实|实|属实|成立|确有其事|对的?|正确的?|可信的?)"
    rf"|(?P<false>{FALSE_NOUN}|假的?|虚假|失实|错的?|说错|有误|错误的?"
    r"|(?:被|遭)?(?:否认|辟谣|推翻|撤回|收回|纠正|更正))"
    r"|(?:街头|坊间|民间|私下)?"
    r"(?:(?P<hypothesis>猜想|猜测|推测|揣测|假设|设想|梦境?|幻想)|(?P<claim>传言|传闻|流言|谣传|谣言))"
)
FABRICATION = re.compile(
    r"(?P<agent>(?:由)?[^的是不非没未里中]{1,6}?)?"
    r"(?:(?:编造|捏造|杜撰|瞎编|虚构|编出来|造谣|编(?=的)|(?:写|说|记|抄)错|骗[人你我他她们]+)的?"
    rf"(?:{CLASSIFIER}(?:{FALSE_NOUN}|故事|消息))?"
    rf"|(?:撒|说|扯)(?:下|出|过)?的?{CLASSIFIER}{FALSE_NOUN})"
)
REPORTED = re.compile(r"[^的是不非没未里中]{0,6}?(?:转述|听来|听说|转告)的(?:消息|说法)?")
COMPARISON = re.compile(r"(?:与|跟|同|和)(?:事实|实际情况|真相|实情|现实|实际)")
AGREEMENT = re.compile(
    r"(?P<true>相?符(?:合)?|一致|相同|吻合)|(?P<false>相反|相悖|矛盾|冲突|有出入)"
)
# A missing verification leaves truth unresolved. It is not a denial,
# and a completed verification must not be mistaken for a pending one.
VERIFICATION = re.compile(
    r"(?:的?(?:真假|真伪|真实性|可信度))?(?:仍|还|尚|暂时)*"
    r"(?:(?P<pending>有待|待|未经|未能|未被|未|无法|难以|没有|没能|没)"
    r"|(?:已经|已)?(?:被|经)?)"
    r"(?:得到)?(?:证实|核实|核查|查证|确认|判定)"
)
UNRESOLVED = re.compile(
    r"(?:的?(?:真假|真伪|真实性|可信度))?(?:仍|还|尚|暂时)*"
    r"(?:存疑|可疑|未明|难辨|不明|未可知|无法判断)"
    r"|(?:是?真(?:的)?(?:还是|或|是)?假(?:的)?|是?假(?:的)?(?:还是|或|是)?真(?:的)?)"
)
SPEECH = re.compile(REPORT.pattern + r"|说[道：:“过]|称[道：:“]|以为|“|「")
MODAL = re.compile(
    r"未曾|不曾|没有|并非|没能|并未|尚未|不是|从未|绝非|没被|若是|假如|如果|似乎|可能|或许|也许|仿佛|打算"
)
CHANNELS = (
    (
        "missed",
        r"(?:没有|没|不曾|并未|从未|未曾|未)(?:听清|听见|听到|听|看见|看到|收到|接到|读到|读)|听不见|不知道|不知情|退信|退回",
    ),
    ("probe", r"试探|套话"),
    ("lie", r"骗称|谎称|撒谎|故意说谎|假称"),
    ("misbelief", r"误以为|误信|误认|错以为"),
    ("forgotten", r"遗忘|忘记|忘了"),
    ("corrected", r"才明白|这才知道|终于明白|得知真相|纠正"),
    ("guess", r"猜想|怀疑|推测|猜测|以为"),
    ("withdrawn", r"不再(?:深信|相信|认定|确信)"),
    ("believed", r"深信|相信|认定|确信"),
    ("read", r"读到|读完|读了|看完了信|拆信读"),
    ("heard", r"听见|听到|听清|听说|听闻|获悉|得知"),
    ("witnessed", r"亲眼(?:看见|看到)?|看见|看到|目睹|见到|瞥见"),
    ("received", r"收到|接到|接过"),
    ("sent", rf"{DISPATCH}|写信"),
    ("claim", r"说|声称|告诉|宣称|自称"),
    ("knows", r"知道|明白"),
)
CHANNEL = re.compile("|".join(f"(?P<{state}>{pattern})" for state, pattern in CHANNELS))
CLAUSE_BREAK = re.compile(
    r"[，,；;。！？!?]|然而|可是|但是|却|但|而且|而|只是|同时|随后|另外|殊不知|其实|实际上|背地里"
    r"|(?:并且|并|也|又|还)(?=.{0,6}(?:听|看见|看到|知道|读到|相信|收到))"
)
DECIDE = re.compile(r"定计|决定|拍板|下令|作主|选择|提出方案|做主|定下|拿主意|出的主意|制定计划")
EXECUTE = re.compile(r"出手|动手|执行|照办|照做|实施|出面|领命|遵命")
NEGATION = re.compile(
    r"否认|辟谣|并非|压根[没不]|从来[没不]|并[不没]|并未|不是|从未|从不|没有|未曾|不曾|绝非|非由|毫无根据|不属实|纯属虚构"
    r"|(?:没|未|不|非)(?:由|曾|能|是|亲自|曾经|真正)?(?:"
    + DECIDE.pattern
    + "|"
    + EXECUTE.pattern
    + ")"
)
CONJECTURE = re.compile(r"假设|倘若|若由|或许|猜想|推测|假定|要是|说不定|也许|怀疑|似乎|[?？]")
CONDITION = re.compile(r"假如|如果|若是|假使|倘使|一旦|只要|除非|倘能|猜测|设想")
QUESTION = re.compile(r"[?？]|是否|究竟|难道|莫非|[吗么呢][。！!\s”」]*$")
RECOVERY = re.compile(r"修复|修好|粘好|重铸|复原|恢复原状")
INTACT = re.compile(r"完好无损|完好如初|完整无缺|完好|无损|完整")
STATE_CHANGE = (
    rf"{objects.RESULT}|{objects.DAMAGE}|破碎|碎成|碎了|毁了|"
    rf"{INTACT.pattern}|{RECOVERY.pattern}"
)
OBJECT_DENIAL = re.compile(
    r"是假的|属虚构|失实|被推翻|遭驳斥|并不成立|毫无依据"
    rf"|(?:没|未|不)(?:被)?(?:{STATE_CHANGE}|唯一)"
)
POSSIBLE_COPY = re.compile(
    r"仿制|复制|赝品|假货|另一|替身|同名|新买|新制|新换|换成|替换|换了|另[枚块柄只张个件面盏方口本把座对套]"
)
NONACTUAL = re.compile(r"但愿|希望|盼望|祈愿|梦见|梦到|梦中|梦里")
OBJECT = re.compile(
    rf"(?:^|[，,。：、“]|将|把|枚|块|柄|只|张|个|件|的|那|这|唯一|原来|{NONACTUAL.pattern}|{RECALL.pattern}|{CONDITION.pattern}|{CONTENT_LEAD})"
    r"([\u3400-\u9fff]{1,6}?)(?:已经|已被|被|已|又|或许|可能|也许|依旧是|依然是|仍然是|仍是|还是|依旧|仍然|仍|竟然|却|还|竟|早已|彻底|重新|尚且|依然|安然|当场|完完全全|并未|没有|未被|没被|不是|并非|并没有|并不|从未|从不|一直|未|没|不|便会|就会|会|自动|自行){0,4}"
    rf"({STATE_CHANGE}|位于|放在|藏在|落在|留在|归于|属于)"
)
# A temporal clause or a predicate without a subject is not a noun.
IMPLICIT_RECOVERY = re.compile(
    r"(?:[\u3400-\u9fff0-9]{1,10}(?:时候|之际|以后|之后|之时|时|后))?"
    r"(?:便|就|才)?(?:将|会|能|可|又|已|已经|可以|将会)?(?:自动|自行)?"
)
DIRECT_CHANGE = re.compile(
    rf"(?<!被)({objects.DAMAGE}|{RECOVERY.pattern})了?+"
    r"(?![在于成为的后]|[一二三四五六七八九十两几数0-9]+[次遍下片半])"
    r"(?:[\u3400-\u9fff]{0,8}?唯一的?)?(?:那|这|一)?(?:枚|块|柄|只|张|个|件)?"
    r"([\u3400-\u9fff]{2,6})(?=[，。！？；\s]|$)"
)
RULE = re.compile(
    r"不得|禁止|严禁|只有.+才|凡是|必须|除非|例外|可以免|方可|否则|期限|时辰内|日内|天内|规定|规矩|约定|暗号|意味着|表示撤"
)
COMMIT = re.compile(
    r"(发誓|立誓|誓要|誓言|决心|决意|一定要|必须要|目标是|要去|想要|打算|承诺|答应|约定|再提起|又提起|再次提起|提到|谈起|提及|说起|提起|重提|暂缓|暂停|搁置|终于完成|完成了|实现了|开始|恢复|重启|重新启动|继续推进|继续)([^，,。！？；：”\s]{2,30})"
)
HOOK = re.compile(
    r"究竟|到底是|为何|为什么|谁是|是谁|何时|总有一天|早晚会|迟早会|答应|发誓|约定|保证|承诺|留下线索|伏笔|谜团|身份不明|下落不明|尚未揭晓|真相大白|兑现了"
)
COST = re.compile(r"代价|失去|牺牲|放弃|承担|受伤|赔上|付出|耗尽|冒险")
RECIPIENT = re.compile(
    rf"(?:向|对)({NAME})(?=行礼|说|问|喊|道谢|奉茶|鞠躬|递)|(?:递给|交给|端给|送给)({NAME})(?=[，。！？；]|$)"
)
TRANSFER = re.compile(
    LEAD
    + rf"({NAME})(?:把|将)(?:那|这)?([零一二三四五六七八九十两0-9]+)?(?:把|枚|张|件|只|盏|块|包)?([\u3400-\u9fff]{{1,8}}?)(?:交给|递给|转交给|送给)({NAME})(?=[，。！？；]|$)"
)
ADDRESS = re.compile(
    r"(?:称呼|唤|喊|叫|改口叫|称为)(?:了(?:声|一声)?|一声|他|她)?[“「]?([\u3400-\u9fff]{1,5})(?=[”」，。！？；]|$)"
)
CONTACT = re.compile(
    r"当面|面对面|递给|交给|端给|奉茶|递茶|问道|答道|对话|交谈|道谢|鞠躬|向.+行礼|行礼|说[：道]"
)
ENDING = re.compile(r"[。！？!?；;]+[”」]?")
SENTENCE = re.compile(r"[^。！？!?；;]{1,900}(?:" + ENDING.pattern + r")?")
BOUNDARY = re.compile(r"[。！？!?；;]")


def followup_status(text):
    """Classify only the next assertion. Keep a question distinct from a reversal."""
    stop = BOUNDARY.search(text, 0, 900)
    sentence = re.sub(rf"[{LAYOUT}]", "", text[: stop.end() if stop else 900]).lstrip("”’」』")
    while lead := INTRO.match(sentence):
        sentence = sentence[lead.end() :]
    conditional = sentence.startswith(("如果", "假如", "倘若"))
    if conditional:
        sentence = sentence[2:]
    if correction := SELF_CORRECTION.fullmatch(sentence.rstrip("。！!？?")):
        if conditional or sentence.endswith(("？", "?")):
            return "hypothesis"
        return "confirmed" if correction["denial"] else "negated"
    if WITHDRAWAL.fullmatch(sentence.rstrip("。！!？?")):
        return "hypothesis" if conditional or sentence.endswith(("？", "?")) else "negated"
    subject = REFERENCE.match(sentence)
    # After a pause the subject can be implicit. Require an operator and
    # a complete predicate, so a new noun cannot reverse the prior claim.
    if not subject and not OPERATOR.match(sentence):
        return None
    tail = sentence[subject.end() :].lstrip("，,") if subject else sentence
    end = re.search("[，,。！？!?；;]", tail)
    clause = tail[: end.start()] if end else tail
    uncertain = conditional or bool(end and end[0] in "？?") or clause.endswith(("吗", "么", "呢"))
    clause = clause.rstrip("吗么呢吧呀啊罢了")
    if subject:
        if UNRESOLVED.fullmatch(clause):
            return "hypothesis"
        if check := VERIFICATION.fullmatch(clause):
            return "hypothesis" if uncertain or check["pending"] else "confirmed"
    negative = False
    copula = False
    # Polarity can precede the whole judgement or just the comparison,
    # as in “并非与事实相反” and “与事实并不相反”.
    comparison = False
    while clause:
        if not comparison and (relation := COMPARISON.match(clause)):
            comparison = True
            clause = clause[relation.end() :]
            continue
        if not (op := OPERATOR.match(clause)):
            break
        copula |= op[0].endswith(("是", "非", "乃", "系", "为", "属"))
        if op.lastgroup == "uncertain":
            uncertain = True
        elif op.lastgroup == "negative":
            negative = not negative
        clause = clause[op.end() :]
    if comparison:
        if not (predicate := AGREEMENT.fullmatch(clause)):
            return None
        kind = predicate.lastgroup
    else:
        kind = predicate_kind(clause, copula)
        if not kind:
            return None
    if uncertain:
        return "hypothesis"
    if kind in {"claim", "hypothesis"}:
        return "confirmed" if negative else kind
    return "negated" if (kind == "false") != negative else "confirmed"


def predicate_kind(clause, copula):
    """An actor can modify a fabrication, but a separate noun cannot be its speaker."""
    body = clause[re.match(CLASSIFIER, clause).end() :]
    if predicate := PREDICATE.fullmatch(body):
        return predicate.lastgroup
    if copula:
        # The head noun, not the identity or description of its speaker,
        # determines the judgement. Do not detach a noun from another topic.
        modifier, _, head = body.rpartition("的")
        if modifier and head and not modifier.startswith(("关于", "有关")):
            nominal = head[re.match(CLASSIFIER, head).end() :]
            if verdict := PREDICATE.fullmatch(nominal):
                return verdict.lastgroup
        if REPORTED.fullmatch(body):
            return "claim"
    if (fabrication := FABRICATION.fullmatch(body)) and (copula or not fabrication["agent"]):
        return "false"
    return None


def retraction_status(text):
    return {"negated": True, "confirmed": False}.get(followup_status(text))


def assertion_text(text):
    """Separate the assertion from a trailing affirmation or a different noun's predicate."""
    comma = max(text.rfind("，"), text.rfind(","))
    if comma >= 0:
        tail = text[comma + 1 :]
        status = followup_status(tail)
        if status == "confirmed":
            return text[:comma]
        # A demonstrative determiner with its own noun is not a reference to
        # the preceding statement. Keep direct corrections of that statement.
        if (
            status is None
            and (subject := REFERENCE.match(tail))
            and (
                noun := re.fullmatch(
                    r"([\u3400-\u9fff]{1,6}?)是(.+?)[。！？!?]?", tail[subject.end() :]
                )
            )
            and not OPERATOR.fullmatch(noun[1])
            and noun[1][-2:] not in text[:comma]
            and predicate_kind(noun[2], copula=True)
        ):
            return text[:comma]
        # A different subject's independent conjecture does not qualify the
        # preceding observation. A demonstrative referring back to it can.
        if (
            re.match(rf"{NAME}(?<![是的属])(?:猜测|猜想|推测|谎称|听说)(?=[\u3400-\u9fff])", tail)
            and not re.search("这|那|此|上述|前述", tail)
            and not OBJECT.search(tail)
        ):
            return text[:comma]
    return text


def indirect_report(prefix):
    """A character hearing, believing or saying a proposition cannot certify its contents."""
    for verb in CHANNEL.finditer(prefix):
        if verb.lastgroup not in {
            "claim",
            "lie",
            "heard",
            "believed",
            "misbelief",
            "guess",
            "missed",
        }:
            continue
        # An already complete receipt in a preceding clause has its own
        # object. A comma immediately after the verb can introduce the report.
        if not re.match(r"[^，,]+[，,]", prefix[verb.end() :]):
            return True
    return False


def object_name(raw):
    """A short unclassified noun can be captured together with its reporting subject."""
    raw = raw.removesuffix("并非")
    if (intro := re.search(CONTENT_LEAD, raw)) and len(raw) - intro.end() >= 2:
        return raw[intro.end() :]
    for marker in (NONACTUAL, RECALL, CONDITION):
        if (cue := marker.search(raw)) and len(raw) - cue.end() >= 2:
            return raw[cue.end() :]
    actor = PERSON.match(raw)
    if actor and (channel := CHANNEL.match(raw, actor.end())):
        noun = raw[channel.end() :]
        if len(noun) >= 2:
            return noun
    return raw


def predicate_scope(text, start):
    """A following independent condition does not qualify this predicate."""
    boundary = re.search("[，,]", text[start:])
    if boundary:
        stop = start + boundary.start()
        following = text[stop + 1 :]
        if CONDITION.search(following) or NONACTUAL.search(following) or OBJECT.search(following):
            return text[:stop]
    return text


def clause_status(text, start):
    """Read the mood of this predicate, including final particles outside short quotes."""
    phrase = re.split("[，,。！？!?；;]", text[start:], maxsplit=1)[0].rstrip("呀啊吧呢啦了 ”」")
    if NONACTUAL.search(text[:start]) or re.search(
        r"(?:的话|(?:就|便|才)(?:好|行|够)|(?:该|能|有)?多好)$", phrase
    ):
        return "hypothesis"
    if phrase.endswith("才怪"):
        return "negated"
    return None


def object_assertion(sentence, name):
    text = assertion_text(sentence)
    start = text.find(name)
    if start >= 0:
        tail = text[start + len(name) :].lstrip("，,")
        predicate = INTACT.search(tail)
        if predicate and objects.ELLIPSIS.fullmatch(tail[: predicate.start()]):
            # A resumptive adverb can carry the explicit noun's own predicate.
            return predicate_scope(text, len(text) - len(tail) + predicate.start())
        return predicate_scope(text, start)
    return text


def object_modality(text, name):
    # A question about a rumour or a denial does not establish either one.
    if re.search(
        rf"(?:会|可以|能|想要?|试图|准备|险些|差一点|差点)(?:自动|自行)?(?:{STATE_CHANGE})", text
    ):
        return "hypothesis"
    if any(p.search(text) for p in (CONJECTURE, CONDITION, QUESTION)):
        return "hypothesis"
    start = text.find(name)
    if start >= 0 and (status := clause_status(text, start)):
        return status
    if NEGATION.search(text) or OBJECT_DENIAL.search(text):
        return "negated"
    if SPEECH.search(text) or indirect_report(text.partition(name)[0]):
        return "claim"
    if MODAL.search(text) or RECALL.search(text):
        return "uncertain"
    if start >= 0 and (predicate := INTACT.search(text, start + len(name))):
        # Only a closed predicate or an adverbial description establishes
        # integrity. A longer complement may instead evaluate the proposition.
        tail = re.split("[，,。！？!?；;]", text[predicate.end() :], maxsplit=1)[0].strip(" ”」")
        if not re.fullmatch(r"(?:了|的)?[啊呀嘛啦]*|地.+|得.+", tail):
            return "uncertain"
    return None


def needs_frame(row):
    """A short display context need not reach the start of the assertion."""
    return (
        row["kind"] in {"object", "knowledge", "choice", "thread"}
        and row.get("retraction_version") != RETRACTION_VERSION
    )


def followup_locator(chapter, *, clipped=False):
    """Share layout scans for observations ending at the same point of this visible edition."""
    paragraphs = chapter["paragraphs"]

    @lru_cache(maxsize=32)
    def locate(position, start):
        for index in range(position, len(paragraphs)):
            para = paragraphs[index]
            if match := CONTENT.search(para["text"], start):
                return para, start, match.start()
            start = 0
        return None

    return locate, source_index(paragraphs, clipped=clipped)


def attach_retraction(row, chapter, locate, position, start):
    """Inspect only the first non-layout text, even if that text is unrelated."""
    found = locate(position, start)
    if found is None:
        return
    para, start, content = found
    status = followup_status(para["text"][content : content + 120])
    if status == "negated":
        row["retracted"] = True
    elif status in {"hypothesis", "claim"} and row["kind"] == "alias":
        if row.get("category") != "人物":
            return
        row["state"] = "candidate"
    elif status in {"hypothesis", "claim"}:
        row["qualification"] = status
    else:
        return
    correction = SENTENCE.match(para["text"], content)
    assert correction is not None
    # Preserve normal indentation. An exceptionally long indent must neither
    # truncate the predicate nor turn a short quote into an unbounded payload.
    if correction.end() - start > 900:
        start = content
    existing = row.get("counter", [])
    # A verified model quote may start after some or all of the indentation.
    if not any(
        e["chapter_id"] == chapter["id"]
        and e["version"] == chapter["version"]
        and e["paragraph_id"] == para["id"]
        and start <= e["start"] <= content
        and e["end"] == correction.end()
        for e in existing
    ):
        row["counter"] = [*existing, anchor(chapter, para, start, correction.end())]


def complete_frame(row, chapter, indexes):
    locate, source = indexes
    e = row["evidence"][0]
    para = chapter["paragraphs"][row["position"]]
    if para["id"] != e["paragraph_id"] or para["text"][e["start"] : e["end"]] != e["quote"]:
        raise ValueError("整理引文与所属段落或版本不符")
    # Do not reconstruct a frame from an arbitrary tail of a longer sentence.
    start = max(0, e["start"] - 900)
    prior = para["text"][start : e["start"]]
    parts = BOUNDARY.split(prior)
    row["sentence_prefix"] = parts[-1] if not start or len(parts) > 1 else None
    # Resolve the event itself, not the start of a sentence that may also
    # describe someone reading a letter or inventing a story.
    quote = e["quote"]
    focus = quote.find(row.get("subject") or row["name"])
    if row["kind"] == "object":
        # The introduction may itself name this item. Prefer the noun
        # attached to the state predicate over a bare occurrence in a title.
        for item in OBJECT.finditer(quote):
            if row["name"] in item[1]:
                focus = item.start(1) + item[1].find(row["name"])
                break
    elif row["kind"] == "choice":
        action = DECIDE.search(quote) or EXECUTE.search(quote)
        if action:
            focus = action.start()
    focus = max(0, focus)
    prefix = row["sentence_prefix"]
    if prefix is not None:
        prefix += quote[:focus]
    # The visible edition supersedes source guesses on older saved rows.
    row.pop("source_modality", None)
    row.pop("after_quotation", None)
    if kind := source(row["position"], e["start"] + focus, prefix):
        row["source_modality"] = kind
    elif prefix and not (CONDITION.search(prefix) or CONJECTURE.search(prefix)):
        # Discard a completed quotation only from the interpretation of
        # the following independent clause, never from its original evidence.
        for closed in END_QUOTE.finditer(prefix):
            row["after_quotation"] = closed.end()
    # Recheck older framed batches, including references in the next paragraph.
    row["retraction_version"] = RETRACTION_VERSION
    # Local evidence is normally a whole sentence. A model may cite just
    # its predicate, so first recover the end of that same assertion.
    text = para["text"]
    end = e["end"]
    if not BOUNDARY.search(e["quote"]):
        stop = ENDING.search(text, end, end + 900)
        if not stop and len(text) - end > 900:
            # A long run of layout alone cannot hide a clause in this paragraph.
            following = locate(row["position"], end)
            if following and following[0]["id"] == para["id"]:
                row["sentence_suffix"] = None
                return
        else:
            end = stop.end() if stop else len(text)
    elif BOUNDARY.match(text, end - 1):
        end = ENDING.match(text, end - 1, end + 900).end()
    row["sentence_suffix"] = text[e["end"] : end]
    comma = max(text.rfind(mark, e["start"], end) for mark in "，,")
    if comma >= e["start"] and followup_status(text[comma + 1 : end]) in {
        "negated",
        "hypothesis",
        "claim",
    }:
        attach_retraction(row, chapter, locate, row["position"], comma + 1)
    else:
        attach_retraction(row, chapter, locate, row["position"], end)


def event_at(text):
    """Recognize a date before the actor or between this actor and its predicate."""
    stamp = STORY_LEAD.match(text)
    if stamp:
        text = text[stamp.end() :]
    if (actor := PERSON.match(text)) and actor["when"]:
        return actor, text[: actor.start("when")] + text[actor.end("when") :]
    return stamp, text


def event_stamp(stamp):
    if stamp is None:
        return {}
    result = {"story_time": stamp["day"] + (stamp["clock"] or "")}
    if (number := day_number(stamp["day"])) is not None:
        result["story_order"] = number
    return result


def preceding_time(prefix, leading):
    """Only standalone date clauses reset the shared time for later actors."""
    for clause in re.split("[，,]", prefix):
        if stamp := STORY_LEAD.fullmatch(clause):
            leading = stamp
        elif DAY.fullmatch(clause.strip()):
            leading = None
    return leading


def names(text):
    text = STORY_LEAD.sub("", text)
    return list(
        dict.fromkeys(
            name
            for m in PERSON.finditer(text)
            if (name := actor_span(m))
            and not SKIP.match(name)
            # A qualifier with a cognition verb is not another character.
            and not (
                (REFERENCE.match(m["name"]) or OPERATOR.match(m["name"]))
                and followup_status(text[m.start("name") :])
            )
        )
    )


def channel(text):
    # The governing verb wins. A speaker saying they saw something establishes
    # a claim, while hearing a claim establishes hearing it.
    if found := CHANNEL.search(text):
        if found.lastgroup == "sent" and found[0] != "写信":
            preceding = text[: found.start()]
            if not MESSAGE.match(text, found.end()) and not (
                (obj := re.search(r"[把将](.+)", preceding)) and MESSAGE.fullmatch(obj[1])
            ):
                return None
        return found.lastgroup, found[0]
    return None


def reception_clauses(text):
    start = 0
    for boundary in CLAUSE_BREAK.finditer(text):
        # Keep a transition between a named actor and its verb. With a
        # second subject or an earlier action it remains a clause break.
        if boundary[0] in {"而", "随后", "，", ","} and (actor := PERSON.match(text[start:])):
            marker = "when" if boundary[0] in "，," else "modifiers"
            if actor.start(marker) <= boundary.start() - start < actor.end(marker):
                continue
        if boundary[0] in {"并且", "并", "也", "又", "还", "却"} and not CHANNEL.search(
            text, start, boundary.start()
        ):
            continue
        if boundary.start() > start:
            yield start, boundary.start()
        start = boundary.end()
    if start < len(text):
        yield start, len(text)


def object_cues(text, lead=""):
    for move in movement.movements(text, lead):
        passage = lead + text if move.get("retrieval") else text
        status = object_modality(passage, move["name"])
        if move.get("retrieval") and status:
            continue
        yield {
            "kind": "object",
            "state": "located",
            "modality": status or ("uncertain" if POSSIBLE_COPY.search(passage) else "fact"),
            **move,
        }
    retold = objects.RETOLD.search(text)
    stored = (
        list(objects.STORED.finditer(text))
        if "收" in text or "存" in text or "放回" in text
        else []
    )

    # A transitive change of state points at its following noun, not the actor.
    targets = {m.start(): m for m in DIRECT_CHANGE.finditer(text)}
    matches = [
        (m[1], m[2], m.start(1), m.start(2))
        for m in OBJECT.finditer(text)
        if m.start(2) not in targets
        and not (retold and m.start(2) == retold.start("verb"))
        and not any(keep.start() <= m.start(2) < keep.end() for keep in stored)
        and not (
            RECOVERY.fullmatch(m[2]) and IMPLICIT_RECOVERY.fullmatch(text[m.start(1) : m.start(2)])
        )
    ]
    matches.extend((match[2], match[1], pos, pos) for pos, match in targets.items())
    matches.extend((m[1] or m[2], "原样收存", m.start(), m.start()) for m in stored)
    if retold and (present := INTACT.match(text, retold.end() + 1)) and text[retold.end()] in "，,":
        matches.append(("", present[0], present.start(), present.start()))
    # A bare adverb is not a second noun. It can resume a named object in the
    # preceding clause, including a past action embedded in that noun phrase.
    for raw, verb, start, predicate in matches:
        name = re.split(r"将|把|那|这|枚|块|只|张|唯一|柄|件|的|个|一(?:面|盏|方|口|本)", raw)[-1]
        name = object_name(name)
        surface = text[start:predicate]
        implicit = not raw or bool(surface and objects.ELLIPSIS.fullmatch(surface))
        past = None
        if (
            implicit
            and retold
            and re.fullmatch("[，,]?", text[retold.end() : start])
            and retold.end() <= start
        ):
            name = retold["name"]
            past = retold
        elif implicit or (name and name in (lead + text[:start])):
            resolved = objects.antecedent(lead + text[:start], "" if implicit else name)
            if resolved:
                name = resolved
            elif implicit:
                continue
        if len(name) < 2 or SKIP.match(name):
            continue
        state = (
            "原样收存"
            if verb == "原样收存"
            else "intact"
            if re.search("完好|无损|完整", verb)
            else "restored"
            if RECOVERY.fullmatch(verb)
            else "located"
            if re.search("在|位于|归于|属于", verb)
            else "destroyed"
        )
        assertion = text if implicit else object_assertion(text, name)
        modality = object_modality(assertion, name) or (
            "uncertain" if POSSIBLE_COPY.search(assertion) else "fact"
        )
        details = {}
        if past and state == "intact":
            details["recalled_damage"] = past["when"]
            details["personal"] = past["by"] in {"亲自", "亲手", "自己"}
        if name not in text and object_modality(lead, name):
            continue
        if name not in text or past or state in {"原样收存", "destroyed"}:
            frame = objects.event_frame(lead + text, name)
            if frame:
                details["object_frame"] = frame
            if lead and (name not in text or frame):
                details["lead_length"] = len(lead)
        yield {
            "kind": "object",
            "name": name,
            "state": state,
            "modality": modality,
            **details,
        }


def cues(text, *, object_lead=""):
    """All cues refer to a single bounded original passage, with no inferred witnesses."""
    people = names(text)
    recall = bool(RECALL.search(text))
    hypothetical = bool(MODAL.search(text))
    voiced = bool(SPEECH.search(text))
    mode = (
        "recall"
        if recall
        else "uncertain"
        if hypothetical
        else "mention"
        if voiced
        else "appearance"
    )
    if nickname := childhood_alias(text, object_lead, REPORT, MODAL):
        yield nickname
    if alias := ALIAS.search(text):
        left, marker, right = alias.groups()
        object_name = re.match(r"^(?:这|那|一)?(?:枚|盏|只|辆|件|把|柄|张|块)(.+)$", left)
        if object_name:
            left = object_name[1]
        if marker in {"原名", "本名", "真名"}:
            left, right = right, left
        if left != right and not SKIP.search(left) and not hypothetical:
            yield {
                "kind": "alias",
                "name": left,
                "target": right,
                "category": "物件" if object_name else "人物",
                "state": "candidate" if voiced or marker == "就是" else "explicit",
            }
    for name in people:
        yield {"kind": "person", "name": name, "state": mode}
    if (
        mode == "appearance"
        and (stop := stopped_person(text, people))
        and not any(rule.search(text) for rule in (CONDITION, CONJECTURE, NEGATION, NONACTUAL))
    ):
        other, span = stop
        yield {"kind": "person", "name": other, "state": mode, "clause": span, "encounter": True}
    for introduction in INTRODUCED.finditer(text):
        name = introduction[1]
        if plausible_actor(name) and not (SKIP.match(name) or NON_SUBJECT.fullmatch(name)):
            yield {"kind": "person", "name": name, "state": "mention"}
    for mention in MENTION.finditer(text):
        if len(mention[1]) <= 3 and not re.match(
            "夺|寻|找|拿|前往|这|此|离开|自己|他|她|当时", mention[1]
        ):
            yield {"kind": "person", "name": mention[1], "state": "recall" if recall else "mention"}
    for relation in RELATION.finditer(text):
        who, access, label, other = relation.groups()
        # Believing a proposition does not establish that its object is a person.
        if label == "相信" and other not in people:
            continue
        if who != other and plausible_actor(who) and not SKIP.match(who) and not SKIP.match(other):
            if "不再" in relation[0]:
                label = "不再" + label
            yield {
                "kind": "relation",
                "name": label,
                "subject": who,
                "target": other,
                "visibility": access or "未明",
                "state": mode,
            }
    for start, end in reception_clauses(text):
        part = text[start:end]
        part_names = names(part)
        if not part_names:
            continue
        person = part_names[0]
        if re.fullmatch(
            r"(?:昨夜|昨晚|前晚|今早|今夜|昨天|明天|早上|晚上)[我你他她](?:就|已|早|才|也|还|早已|早就)?",
            person,
        ):
            continue
        if message := channel(part[part.index(person) + len(person) :]):
            state, method = message
            if state in {"heard", "read", "witnessed", "received", "knows"} and MODAL.search(
                part[: part.index(method)]
            ):
                state = "uncertain"
            yield {
                "kind": "knowledge",
                "clause": (start, end),
                "name": person + "·" + method,
                "subject": person,
                "state": state,
                "channel": method,
            }
    yield from object_cues(text, object_lead)
    for transfer in TRANSFER.finditer(text):
        giver, count, name, owner = transfer.groups()
        quantity = day_number("第" + count + "天") if count else None
        yield {
            "kind": "object",
            "name": name,
            "owner": owner,
            "before": giver,
            "after": owner,
            "people": [giver, owner],
            "state": "transferred",
            **({"quantity": quantity} if quantity is not None else {}),
            "modality": "uncertain" if voiced or hypothetical or recall else "fact",
        }
    if RULE.search(text):
        yield {
            "kind": "rule",
            "name": text[:42],
            "state": "例外" if re.search("除非|例外|免除", text) else "待核规则",
        }
    goals = list(COMMIT.finditer(text))
    for goal in goals:
        verb, title = goal.groups()
        state = (
            "pause"
            if verb in {"暂停", "搁置", "暂缓"}
            else "mention"
            if re.search("提|谈起|说起", verb)
            else "payoff"
            if re.search("完成|实现", verb)
            else "action"
            if verb in {"开始", "恢复", "重启", "重新启动", "继续推进", "继续"}
            else "advance"
        )
        yield {
            "kind": "thread",
            "name": title,
            "state": state,
            "people": people,
            "goal": title,
            "category": "候选线",
            **({"clause": goal.span()} if len(goals) > 1 else {}),
        }
    if HOOK.search(text):
        yield {
            "kind": "hook",
            "name": text[:50],
            "state": "planted" if "真相大白" not in text else "advanced",
        }
    decision = DECIDE.search(text)
    execution = EXECUTE.search(text)
    if decision or execution or COST.search(text) or CONTACT.search(text) or ADDRESS.search(text):

        def actor(match):
            if not match:
                return ""
            fragment = re.split(r"[，,；。！？：]", text[: match.start()])[-1]
            fragment = STORY_LEAD.sub("", fragment)
            direct = re.search(
                rf"(?:由|是|让|叫|请|^)({NAME})(?:{TRANSITION})?(?:{VISIBILITY})?(?:亲自|本人|最后|来|仍|才|又|最终|先|负责|只管|负责最后|却|已|独自)?$",
                fragment,
            )
            if direct and plausible_actor(direct[1]) and not SKIP.match(direct[1]):
                return direct[1]
            return next((name for name in people if name in fragment), "")

        who, how = actor(decision), actor(execution)
        addr = ADDRESS.search(text)
        if recipient := RECIPIENT.search(text):
            people.append(recipient[1] or recipient[2])
        yield {
            "kind": "choice"
            if decision or execution
            else "contact"
            if CONTACT.search(text) or addr
            else "event",
            "name": "选择与执行"
            if decision or execution
            else "交谈与称呼"
            if CONTACT.search(text) or addr
            else "代价",
            "people": list(dict.fromkeys([p for p in [*people, who, how] if p])),
            "decider": who,
            "executor": how,
            "address": addr[1] if addr else "",
            "opportunity": "unknown",
            "state": mode,
            "cost": text[:100] if COST.search(text) else "",
        }


def extract(chapter, *, clipped=False):
    from .knowledge import contextual_knowledge

    indexes = followup_locator(chapter, clipped=clipped)
    for pos, para in enumerate(chapter["paragraphs"]):
        text = para["text"]
        if not text.strip():
            continue
        # An untagged paragraph is still an observable passage; retain its complete range.
        yield {
            "kind": "scene",
            "name": "场景",
            "position": pos,
            "opportunity": "unknown",
            "end": len(text),
            "evidence": [anchor(chapter, para, 0, min(48, len(text)), context=False)],
        }
        for sentence in SENTENCE.finditer(text):
            part = sentence[0]
            dates = list(DAY.finditer(part))
            leading = STORY_LEAD.match(part) if dates else None
            stamp = {}
            if len(dates) == 1:
                if leading:
                    stamp = event_stamp(leading)
                elif not re.search("[，,]", part):
                    stamp = event_stamp(event_at(part)[0]) or {"story_time": dates[0][0]}
            for observation in cues(
                part, object_lead=objects.local_passage(text, sentence.start())
            ):
                left, right = observation.pop("clause", (0, len(part)))
                if observation.pop("encounter", False) and indexes[1](
                    pos, sentence.start() + left, part[:left]
                ):
                    continue
                if observation["kind"] == "alias":
                    if "乳名" in part or "小名" in part:
                        start = sentence.start() + left
                        if indexes[1](pos, start, ""):
                            observation["state"] = "candidate"
                    attach_retraction(observation, chapter, indexes[0], pos, sentence.end())
                timing = stamp
                if observation["kind"] == "knowledge" and dates:
                    # A personal date belongs only to this clause. A date in
                    # the message contents never dates its recipient.
                    local_time, _ = event_at(part[left:right])
                    moment = local_time or (
                        preceding_time(part[:left], leading) if len(dates) > 1 else leading
                    )
                    timing = event_stamp(moment)
                    if moment and moment["clock"]:
                        day, clock = time_key(moment)
                        if day is not None:
                            timing["event_point"] = f"{day}/{clock}"
                record = dict(
                    **observation,
                    **timing,
                    position=pos,
                    evidence=[
                        anchor(chapter, para, sentence.start() + left, sentence.start() + right)
                    ],
                )
                if length := record.pop("lead_length", None):
                    record["object_passage"] = anchor(
                        chapter, para, sentence.start() - length, sentence.start() + right
                    )
                if needs_frame(record):
                    complete_frame(record, chapter, indexes)
                if record.get("retrieval"):
                    record["evidence"].append(record["object_passage"])
                yield record
    yield from contextual_knowledge(chapter, indexes)


def local_batch(chapter, run_id: UUID):
    from .boundaries import chapter_boundary

    records = list(extract(chapter))
    paras = chapter["paragraphs"]
    return Extraction(
        chapter["id"],
        chapter["version"],
        "local",
        run_id,
        records,
        {
            "paragraphs": len(paras),
            "codepoints": sum(len(p["text"]) for p in paras),
            "scenes": sum(r["kind"] == "scene" for r in records),
            "source_hash": digest([[p["id"], p["text"]] for p in paras]),
            "boundary": chapter_boundary(chapter, records=records),
        },
    )
