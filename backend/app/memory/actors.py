"""Resolve local actor spans at their source before grouping people across chapters."""

import re

from .event_time import ACTOR_TIME

# These are cues for candidate spans, never a dictionary of characters from a manuscript.
NAME = r"[\u3400-\u9fff·]{2,4}?"
LEAD = r"(?:^|[，,；。！？：:、“”\s])(?:后来|原来|当时|其实|此时|于是|随后|直到|那天|当天|只见|却见|据说|据传|传言|传闻)?"
VISIBILITY = r"当众|公开|私下|暗中|表面上"
TRANSITION = r"仍然|开始|转而|不再|终于|依旧|仍|却|又"
IDENTITY = r"本名|又名|原名|别名|绰号|化名|就是"
# Sentence transitions may precede or follow a name. Single-character
# modifiers belong after it only (e.g. 曾 can also be a surname).
CONNECTOR = r"随后|于是|转而|进而|接着|紧接着|随即|继而|忽然|突然|连忙|赶紧|立刻"
ACTOR_LEAD = LEAD + rf"(?:{CONNECTOR})?"
ADVERB = (
    rf"{CONNECTOR}|仍旧|{TRANSITION}|已经|曾经|早已|早就|刚刚|依然|竟然|偏偏|一个人|独自|正在|"
    r"特意|专门|故意|反而|反倒|倒是|渐渐|慢慢|缓缓|默默|轻轻|偷偷|悄悄|静静地|"
    r"亲自|亲耳|亲眼|当面|[曾已才也还刚竟就便正]"
)
MODIFIER = (
    rf"{VISIBILITY}|也许|{ADVERB}|并没有|并没|从未|没有|并不|并未|不曾|未曾|尚未|否认|称已|"
    r"准备|计划|可能|预定|预计|希望|或许|愿意|想要|想(?!起)|[欲会要怕](?=把|将|送出|寄出|发出|派人传)|[不没未]"
)
MODIFIERS = re.compile(rf"(?:{MODIFIER})++")
DISPATCH = r"发出|寄出|派人传|送出"
# 封 licenses productive letter compounds, but a general classifier or
# unquantified noun needs a recognizable message head. Do not take a
# prefix like 信 in 信封, or an attributive phrase like 家书的复印件.
COUNT = r"(?:这|那)?[一二三四五六七八九十百两几数0-9]*"
LETTER = r"(?:家|手|回|亲笔|求援|告急|战|情|密|遗)书|(?:书|回|复|公|密|邀请)函"
MESSAGE = re.compile(
    rf"(?:了|过)?(?:给[\u3400-\u9fff]{{2,4}})?{COUNT}"
    rf"(?:封(?:[\u3400-\u9fff]{{1,10}}的)?(?:[\u3400-\u9fff]{{0,5}}(?:信|函)|{LETTER})|"
    r"(?:封|条|份|则|道|张|个|枚|件)?(?:加急|紧急|秘密|匿名|求救|求援|告急|撤退|约定的|亲笔)?"
    rf"(?:{LETTER}|短信|密信|书信|家信|回信|急信|信件|信函|信笺|信号|信|请柬|请帖|"
    r"电报|密电|邮件|消息|口信|通知|警报|情报|暗号|命令|军令|密令|纸条|字条|便条|文书|话))"
    r"(?=$|[^\u3400-\u9fff]|给|了|过|吗|呢|吧|后|时|又|并|随后|却|而|才|就)"
)
PERSON = re.compile(
    ACTOR_LEAD + rf"(?P<name>{NAME})(?=(?:{IDENTITY})|"
    rf"(?:(?:准备|计划|打算|预计|预定|可能|也许|希望|或许|否认|将会|[想欲要将会])?{ACTOR_TIME})?+"
    rf"(?P<modifiers>(?:{MODIFIER})*+)"
    r"(?:猜想|猜测|推测|决定|定计|下令|拍板|负责|执行|出手|选择|提出|拒绝|答应|喊|说|宣布|告诉|听|看见|看到|目睹|瞥见|看着|相信|深信|确信|误信|误以为|知道|得知|认出|发现|问|答道|低声|递|端|接过|接到|拉住|跑|走|站|坐|转身|回到|写信|读|收到|收信|撒谎|谎称|骗称|声称|假称|宣称|自称|以为|信任|怀疑|提防|欺骗|摇头|点头|解释|回忆|想起|对|向|把|将|从|拿|取|笑|哭|推|敲|想要|发誓|立誓|打算|望|抬|叫|"
    rf"(?:请|命令|让)(?=[他她](?:把|将))|称?(?P<send>{DISPATCH})))"
)
SKIP = re.compile(
    r"^(?:前|上)一?(?:章|回)(?:中|里|末)?所?$"
    r"|^(?:他|她|我|你|谁|有人|大家|众人|他们|这里|如今|那时|第二|第[一二三四五六七八九十]+|这时|那天|今日|昨日|不会|没有|不是|然而|可是|如果|只要|原来|其实|[一二三四五六七八九十]+天)"
)
RELATION = re.compile(
    ACTOR_LEAD
    + rf"({NAME})(?:对|向)?(?:{ADVERB})*+({VISIBILITY})?(?:{ADVERB})*+(信任|相信|怀疑|提防|戒备|背叛|喜欢|爱慕|讨厌|保护|依赖|畏惧|追随|欺骗|原谅|憎恨|疏远)({NAME})(?=[，。！？；的\s]|$)"
)


# These are weak subject cues only. A title can still be a documented
# alias or an explicit identity in a model or author observation.
NON_SUBJECT = re.compile(
    r"(?:只有|还有|仅有|只剩|剩下)[一二三四五六七八九十几两]+"
    r"|.*(?:有人|众人|旁人|路人|大伙|大家)"
    r"|(?:昨夜|今夜|明早|明天|天明|天亮|早上|晚上|昨天|今晚)?[我你他她](?:就|才|去|来|要|再)*"
    r"|(?:隔|沿|顺|趁|朝|向|对|冲)着.+|替.{2,3}"
    r"|(?:抬|举|伸|挥)(?:起)?手(?:指)?|(?:被|叫|让).+[卷带吹冲拖抢赶送拉]"
    r"|(?:信中|信里|信上|信件中|信纸上|信差|邮差|侍者|伙计|店员|侍卫|门卫|仆人|丫鬟|小厮|师父|师傅|母亲|父亲)"
)
INTRODUCED = re.compile(
    rf"(?:另有|还有|又有)一(?:位|名)(?:名叫|叫作?|名为)?({NAME})(?=[，,](?:是|乃|为))"
)


CONFRONT = re.compile(
    rf"(?:^|(?<=[，,。]))(?P<who>{NAME})(?:就|便)?(?:把|将)(?P<other>{NAME})(?P<verb>堵|拦|留|挡|叫)住?(?:在了?[\u3400-\u9fff]{{1,8}})?[。！]$"
)

# A noun after 把/将 is usually not a person. For a previously unseen
# participant, require a conventional surname and a given name. This
# intentionally misses unusual names rather than turning props into actors.
SURNAME = (
    r"(?:欧阳|司马|上官|诸葛|慕容|夏侯|令狐|皇甫|东方|南宫|宇文|尉迟|公孙|独孤|长孙|端木|"
    r"[王李张刘陈杨黄赵吴周徐孙马朱胡郭何林高罗郑梁谢宋唐许韩冯邓曹彭曾肖田董潘袁蔡蒋余于杜"
    r"叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石廖贾夏韦付方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎"
    r"贺顾毛郝龚邵万钱严赖覃武戴莫孔向汤常温康施文牛樊梅华季章傅齐兰安乔祝辛阮殷易凌包宁时"
    r"盛霍裴邢邝穆柳蓝迟路祁庄曲童萧容冷池俞卓闻楚燕云景席姬洛甘裘翁连游岑费关蒙])"
)
PERSONAL_NAME = re.compile(SURNAME + r"[\u3400-\u9fff]{1,2}")
FAMILIAR_NAME = re.compile(rf"阿[\u3400-\u9fff]|老{SURNAME}")
NON_PERSONAL = re.compile(
    r"[的这那几]|(?:先生|小姐|夫人|公子|老爷|大夫|掌柜|师傅|师父|大人|将军|老师|大爷|姑娘|"
    r"队长|经理|主任|老板|医生|警官|孩子|少年|老人|小孩|门卫|管家|卫兵|侍卫|学生|士兵|客人|"
    r"路人|他人|别人|大家|众人|有人|[伯叔姨婶哥姐弟妹爷奶爸妈嫂]|"
    r"[门桥道巷街口路墙窗洞河湖湾港镇村县城关山谷楼院寺庙亭阁站店宅府阶坡]|"
    r"[车船马狗猫水火沙石块板箱盒袋伞包书信牌刀剑锁灯绳布])$"
)


def stopped_person(text, people):
    if not people or ("把" not in text and "将" not in text):
        return
    encounter = CONFRONT.search(text)
    if not encounter or encounter["verb"] == "留":
        return
    who, other = encounter["who"], encounter["other"]
    if who not in people or who == other or other in people:
        return
    if re.search(r"[想要未没不拟若欲会能]|打算|准备|假装|计划|可能|试图", who):
        return
    if (
        PERSONAL_NAME.fullmatch(other)
        and plausible_actor(other)
        and not NON_SUBJECT.fullmatch(other)
        and not NON_PERSONAL.search(other)
    ):
        return other, encounter.span()


def plausible_actor(label):
    # Adverbs are modifiers of a verb. A plural marker belongs to a
    # collective even if the weak name match also absorbed a movement verb.
    return not (MODIFIERS.fullmatch(label) or label.endswith("们"))


# In a locative inversion the participant follows the verb. A directional
# suffix alone is not evidence against a name or an established alias.
LOCATIVE = re.compile(r"(?:[前后旁边上下里外内间中侧口处端畔角头顶脚尾底岸]|附近|对面)$")
POSTPOSED = re.compile(
    r"(?:悄悄地)?(?:[站坐][着了]|走(?:进|出|过|上|下)?来(?:了)?)"
    r"(?:(?P<group>[一二三四五六七八九十两几数0-9]+(?:位|名|群|队|排|对)|"
    r"(?:位|名)(?=[\u3400-\u9fff])|"
    r"[一二三四五六七八九十两几数0-9]*个(?:人(?=[，。！？；、\s]|$)|"
    r"[男女]人|陌生人|老人|少年|少女|孩子|小孩|姑娘|小伙子|行人|客人|士兵))|"
    r"[一二三四五六七八九十两几数0-9]+人|有人|众人|[男女]人|老人|少年|少女|孩子|侍卫|守卫|客人|士兵)"
)


def actor_span(match):
    """Only a relation at this exact occurrence can refine the generic actor cue."""
    text = match.string
    label = match["name"]
    if match["modifiers"] is not None:
        # A split inside a multi-character modifier (却早 + 已) is still
        # an omitted subject, regardless of where the regex placed the cut.
        if MODIFIERS.fullmatch(label + match["modifiers"]):
            return None
        # A measured group supplies its own subject even at an
        # unfamiliar place. Bare nouns need a spatial cue as well.
        inversion = POSTPOSED.match(text, match.end("modifiers"))
        if inversion and (inversion["group"] or LOCATIVE.search(label)):
            return None
    # Sending and emitting a sound share a verb. Only a message and a
    # plausible named sender justify introducing a new person here.
    if match["send"] and not (
        (PERSONAL_NAME.fullmatch(label) or FAMILIAR_NAME.fullmatch(label))
        and not NON_PERSONAL.search(label)
        and not re.search(
            r"[与和让请叫被替想称拟未没不正已将要才又也向给会能]",
            label[1:],
        )
        and MESSAGE.match(text, match.end("send"))
    ):
        return None
    relation = RELATION.match(text, match.start())
    name = match["name"]
    if relation and relation.start(1) == match.start("name"):
        name = relation[1]
    elif (
        text.startswith("向", match.end("name"))
        and len(name) >= 3
        and (name[-1] in "扑冲奔" or name[-2] == "们")
    ):
        # A direction verb belongs to the action, not to the preceding subject.
        name = name[:-1]
    if (
        len(name) == 4
        and name.endswith(("乳名", "小名"))
        and text.startswith("叫", match.end("name"))
    ):
        name = name[:-2]
    return name if plausible_actor(name) and not NON_SUBJECT.fullmatch(name) else None


def recheck_local_actor(row):
    """Replay only positively identified mis-splits, leaving immutable evidence untouched."""
    if row["source"] != "local" or (
        row["kind"] not in {"person", "knowledge"} and not row.get("people")
    ):
        return row
    text = row["evidence"][0]["quote"]
    corrections = {}
    for match in PERSON.finditer(text):
        raw = match["name"]
        actual = actor_span(match)
        # A former local candidate may include all or part of a modifier
        # chain. Never change a separately attested complete name.
        suffix = match["modifiers"] or ""
        for length in range(1, min(4 - len(raw), len(suffix)) + 1):
            corrections.setdefault(raw + suffix[:length], actual)
        # A separate valid occurrence of the complete name takes priority.
        if actual == raw or raw not in corrections:
            corrections[raw] = actual
    if not any(label != value for label, value in corrections.items()):
        return row
    if row["kind"] == "person":
        name = corrections.get(row["name"], row["name"])
        return dict(row, name=name) if name else None
    if row["kind"] == "knowledge" and row["subject"] in corrections:
        subject = corrections[row["subject"]]
        if not subject:
            return None
        title = row["name"].replace(row["subject"], subject, 1)
        return dict(row, subject=subject, name=title)
    if row.get("people"):
        people = [corrections.get(n, n) for n in row["people"]]
        row = dict(row, people=list(dict.fromkeys(n for n in people if n)))
        for key in ("decider", "executor"):
            if row.get(key) in corrections:
                row[key] = corrections[row[key]] or ""
    return row
