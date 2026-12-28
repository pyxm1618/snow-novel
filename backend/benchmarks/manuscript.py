"""Deterministic synthetic Chinese text. No outside corpus or model is used."""

from dataclasses import dataclass
from random import Random

VOLUMES = ("第一卷 白石", "第二卷 落潮", "第三卷 南枝")
ROUTE = "顾岚决定走北汊，阮衡执行开闸。"
COUNTER = "阮衡决定走北汊，顾岚执行开闸。"
RELIC = "第七天，唯一的青鸾印完好无损。"
DENIAL = "第七天，阮衡谎称青鸾印完好无损。"
NAMES = ("沈铎", "魏清", "池帆", "徐白", "季青", "云夷", "柳庭", "孟乔", "丁墨", "林觉")
PLACES = ("旧埠", "城下", "河口", "神龛背后", "木桥", "北巷", "戏楼", "山顶", "雨棚", "马厩")
OBJECTS = ("茶盏", "黄纸", "车辙", "青布", "酒旗", "门钉", "灯芯", "盐斗", "长篙", "蒲扇")
TIMES = ("清晨", "天快黑的时候", "暮色里", "打更前", "午后", "雨停时", "霜降", "月上柳梢")
ACTIONS = ("寻不着", "捡起", "擦去", "遮住", "扶正", "点数", "指着", "留意", "拂过", "俯身端详")
SOUNDS = ("一声猫叫", "更鼓", "南来的雁鸣", "急促的足音", "断断续续的水声", "一阵轻咳")
WEATHER = ("细雨", "薄雪", "逆风", "秋阳", "潮气", "晨雾", "灯影", "冷风", "落叶", "尘沙")


@dataclass(frozen=True)
class Chapter:
    volume: str
    title: str
    paragraphs: tuple[str, ...]


def sentence(rng):
    who, where, item, when, action, sound, weather = (
        rng.choice(group) for group in (NAMES, PLACES, OBJECTS, TIMES, ACTIONS, SOUNDS, WEATHER)
    )
    return rng.choice(
        (
            f"{when}，{where}的{item}上积满了灰，{who}俯身掸去一层，露出底下的描金。",
            f"{where}传来{sound}，{who}连忙{action}那边的{item}，手腕一抖，袖口也湿了。",
            f"“你瞧，{weather}又来了！”{who}的嗓音被{sound}盖住，只余半句话。",
            f"待到{when}，{who}在{where}寻了好久，才从{item}旁边捻起一粒盐。",
            f"{who}刚要{action}{where}的{item}，身后一阵{sound}，惊得人不敢再动。",
            f"远处的{where}在{weather}里若隐若现，近前的{item}倒映出{who}的侧脸。",
            f"“{where}怎么会有{item}？”{who}绕到背后，那里空空荡荡，唯有{weather}。",
            f"{when}的{weather}拖住了行程。{who}顺着{sound}一路摸到{where}。",
        )
    )


def landmarks(count):
    return {
        0: (
            "第七章，我翻了三遍才敢往下看。",
            "　𠮷🚤e\u0301  ",
            "",
            "顾岚决定渡江，阮衡执行摆渡。",
            "第一天，唯一的青鸾印摔碎了。",
            "阮衡发誓找回图册。",
        ),
        count // 4: ("林桥化名雁回。", "阮衡提起找回图册。"),
        count // 2: (COUNTER, "沈铎没收到密令。", "阮衡提起找回图册。"),
        count * 3 // 4: ("江辞化名雁回。", "阮衡暂缓疏通暗渠。"),
        count - 1: ("顾岚决定停船，阮衡执行抛锚。", RELIC, "阮衡化名南槐。"),
    }


def generate(size):
    """Count body code points only, including punctuation and excluding line endings."""
    if size < 20_000 or size % 2500:
        raise ValueError("Use a multiple of 2,500 at least 20,000")
    count = size // 2500
    rng = Random(size)
    inserts = landmarks(count)
    book = []
    for i in range(count):
        special = inserts.get(i, ())
        body = [f"{rng.choice(NAMES)}看见{rng.choice(PLACES)}亮起了第{i + 1}盏灯。"]
        remaining = 2500 - sum(map(len, (*special, *body)))
        while remaining:
            length = min(remaining, rng.randint(80, 220))
            if 0 < remaining - length < 50:
                length = remaining
            text = ""
            while len(text) < length:
                text += sentence(rng)
            body.append(text[: length - 1] + "。")
            remaining -= length
        middle = len(body) // 2
        body[middle:middle] = special
        heading = f"第{i + 1}章 落潮" if i % 2 == 0 else f"第{i + 1}回 无灯"
        book.append(Chapter(VOLUMES[3 * i // count], heading, tuple(body)))
    return book


def render(book, *, upload=False):
    lines = []
    previous = None
    for chapter in book:
        if chapter.volume != previous:
            previous = chapter.volume
            lines.append(previous)
        lines.extend((chapter.title, *chapter.paragraphs))
    if upload:
        return "\r\n".join(lines).encode("utf-8-sig")
    return "\n".join(lines).encode()
