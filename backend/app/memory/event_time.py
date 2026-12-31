"""Explicit event times. Calendar dates can be compared, never ordered as story days."""

import re

from app.editorial.events import CLOCK_TIME, story_time
from app.parser import ordinal

NUMBER = r"[零〇一二三四五六七八九十百千两\d]{1,8}"
STORY_DAY = rf"第{NUMBER}[天日]"
# The first character of 一早 can also end a calendar day. Give that
# period priority, except where the whole following word is 早晨 or 早上.
CALENDAR_DAY = rf"(?:{NUMBER}(?=一早(?!晨|上))|{NUMBER})"
CALENDAR = rf"(?:{NUMBER}年)?{NUMBER}月(?:初?{CALENDAR_DAY}[日号]?)?|初{CALENDAR_DAY}|{NUMBER}日"
TIME = (
    rf"(?P<day>{STORY_DAY}|{CALENDAR})(?P<clock>一早|{CLOCK_TIME}|拂晓|天明|午正|子正|半夜十二点)?"
)
STORY_LEAD = re.compile(rf"^\s*[在于]?{TIME}[，,\s]*")
ACTOR_TIME = rf"(?P<when>\s*[在于]?{TIME}\s*(?:[，,]\s*)?)"
DAY = re.compile(
    rf"{STORY_DAY}|{CALENDAR}|{NUMBER}(?:年|天|时辰)(?:前|后)?|次日|昨日|当天|当晚|此后|从前"
)
NUMERAL = re.compile(NUMBER)


def day_number(value):
    if re.fullmatch(STORY_DAY, value):
        token = value[1:-1]
        if token.isdecimal() or re.fullmatch(
            r"(?:[一二三四五六七八九两]千零?)?(?:[一二三四五六七八九两]百零?)?"
            r"(?:[一二三四五六七八九两]?十)?[一二三四五六七八九两]?",
            token,
        ):
            return ordinal(token)
    return None


def time_key(stamp):
    """Keep the precision and the calendar kind when normalizing a comparison."""
    day = day_number(stamp["day"])
    if day is None and not stamp["day"].startswith("第"):
        day = NUMERAL.sub(lambda m: str(ordinal(m[0])), stamp["day"]).replace("号", "日")
    clock = story_time(stamp["clock"] or "")
    return day, NUMERAL.sub(lambda m: str(ordinal(m[0])), clock)
