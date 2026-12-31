"""Resolve local object references within a small, already visible part of a paragraph."""

import re

from .sources import MARK

NOUN = r"[\u3400-\u9fff]{1,8}?"
UNIT = r"[枚块柄只张个件面盏方口本把座对套尊支颗根条]"
DETERMINER = rf"(?:唯一的?)?(?:(?:这|那|一|同一){UNIT})?"
DAMAGE = r"摔碎|击碎|砸碎|打碎|敲碎|烧毁|毁掉|焚毁|销毁|砸烂|撕碎"
RESULT = r"(?:碾|轧|磨|砸|击|摔|压|捣|敲|碎|化)(?:成|为)(?:了)?(?:[\u3400-\u9fff]{0,2}?粉(?:末)?|灰烬|碎片|碎屑|齑粉)"
KEEP = r"原样|照原样|原封不动地?|完好无损地?"
STORE = r"收好|收起|保存好|收存|封存|放回"
HOLD = r"取出|拿出|掏出|拿起|举起|捧起|接过|摸出|取下|拾起|亮出|握住|捡起"
PLACED = re.compile(
    rf"(?:把|将){DETERMINER}({NOUN})(?=放到|放在|搁在|放上|摆在|置于|摆上|放进|放入|扔进|举到|置在|移到)"
    rf"|(?:{HOLD})了?{DETERMINER}({NOUN})(?=[，,。；;！!？?]|$)"
)
STORED = re.compile(
    rf"(?:{KEEP})(?:把|将)?(?:{STORE})了?{DETERMINER}({NOUN})(?=[，,。；;！!？?]|$)"
    rf"|(?:把|将){DETERMINER}({NOUN})(?:{KEEP})(?:{STORE})"
)
# An attributive verb describes a past action. It is not the main clause's predicate.
RETOLD = re.compile(
    rf"(?P<when>昨夜|昨晚|昨日|昨天晚上|昨天|前夜|前晚|此前|先前|早先|之前)"
    rf"(?P<by>亲手|亲自|自己|他|她)?(?P<verb>{DAMAGE}|{RESULT})了?的"
    rf"(?:那|这|同一){UNIT}?(?P<name>{NOUN})(?=[，,。；;！!？?]|$|仍|还|依然|依旧|却)"
)
ADVERB = (
    r"(?:仍然|依旧|依然|竟然|居然|竟|却|还|又|仍|也|是|一直|照样|果然|已然|已经|已|安然|尚且|都|就)"
)
ELLIPSIS = re.compile(
    rf"(?:它|其)?(?:{ADVERB}|没有|并非|并未|不是|未被|没被|未|没|不|被|可能|或许|也许){{0,5}}"
)
COMPETING = re.compile(
    rf"(?:另|又一|两|几|第二){UNIT}|同名|新买|新换|新制|换成|换了|替换|仿制|复制|赝品|假货|替身|[与和及、]"
)
SHIFT = re.compile(
    r"次日|翌日|第二天一早|隔天|数日后|多年后|从前|当年|当时|回忆|想起|梦见|据说|听说|传闻|谎称|假如|如果"
)
START_DAY = re.compile(
    r"^\s*(初[一二三四五六七八九十]|第[一二三四五六七八九十百两0-9]+[天日])"
    r"(夜间|晚上|夜里|深夜|入夜|当晚|晚间|夜|傍晚|[子丑寅卯辰巳午未申酉戌亥]时|清晨|早上|上午|中午|午后|下午)?(?=[，,。；;\s])"
)
ACTOR = re.compile(
    rf"(?:^|[，,。；;])([\u3400-\u9fff]{{2,4}}?)(?:从[^，,。；;]{{1,8}}?)?(?:把|将|{HOLD})"
)


PLACE = re.compile(
    r"(?:^|[，,。；;])在?([\u3400-\u9fff]{1,5}[府院库坊店馆楼阁房宅室城村岛寺庙])[里中内外]?(?=[，,。；;])"
)


def antecedent(prefix, surface):
    """Require a single compatible introduced noun. Never scan into a later clause."""
    if MARK.search(prefix) or COMPETING.search(prefix) or SHIFT.search(prefix):
        return None
    nouns = {
        m[1] or m[2]
        for m in PLACED.finditer(prefix)
        if not surface or (m[1] or m[2]).endswith(surface)
    }
    if len(nouns) == 1:
        noun = nouns.pop()
        if len(noun) >= 2 and not re.search("的|[这那]些", noun):
            return noun
    return None


def local_passage(paragraph, start):
    """Carry at most two short preceding sentences within this paragraph."""
    prefix = paragraph[max(0, start - 160) : start]
    ends = list(re.finditer(r"[。！？!?；;]+[”」]?", prefix))
    if len(ends) > 2:
        return prefix[ends[-3].end() :]
    return prefix if len(prefix) == start else ""


def event_frame(text, name):
    """Keep calendar families apart. A day of month is not an absolute story day."""
    date = START_DAY.match(text)
    if not date or MARK.search(text) or SHIFT.search(text) or COMPETING.search(text):
        return None
    if re.search(
        r"第[一二三四五六七八九十百两0-9]+[天日]|初[一二三四五六七八九十]", text[date.end() :]
    ):
        return None
    actors = {
        m[1] for m in ACTOR.finditer(text) if name in re.split("[，,。；;]", text[m.end() :])[0]
    }
    if len(actors) != 1:
        return None
    actor = actors.pop()
    if re.match("我|你|他|她|有人|大家|自己|众人|某人", actor):
        return None
    places = set(PLACE.findall(text))
    if len(places) > 1:
        return None
    return {
        "actor": actor,
        "day": date[1],
        "period": date[2] or "",
        "place": next(iter(places), ""),
    }


def linked_night(early, late, when, day_number):
    if not early or not late or early["actor"] != late["actor"]:
        return False
    if early.get("place") != late.get("place"):
        return False
    if when not in {"昨夜", "昨晚", "昨天晚上"} or early["period"] not in {
        "夜间",
        "晚上",
        "夜里",
        "深夜",
        "入夜",
        "当晚",
        "晚间",
        "夜",
        "戌时",
        "亥时",
    }:
        return False
    first, last = early["day"], late["day"]
    if first.startswith("初") and last.startswith("初"):
        return "一二三四五六七八九十".index(last[1]) - "一二三四五六七八九十".index(first[1]) == 1
    day = day_number(first)
    return day is not None and day_number(last) == day + 1
