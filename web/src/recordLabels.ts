import type { MemoryRecord } from "./memory";

const kinds = new Map(
  Object.entries({
    rule: "世界规则",
    object: "物件",
    place: "地点",
    event: "事件",
    choice: "选择",
    contact: "交谈",
    conflict: "疑似冲突",
    doubt: "存疑",
    plan: "计划",
    personality: "人物",
  }),
);

export function recordKind(kind: string) {
  return kinds.get(kind) ?? kind;
}

const states = new Map(
  Object.entries({
    destroyed: "已毁坏",
    restored: "已复原",
    intact: "完好",
    located: "位置或归属",
    transferred: "已转交",
    explicit: "原文明示",
    candidate: "候选，待核",
    disputed: "有争议",
    recall: "回忆",
    mention: "提及",
    appearance: "出场",
    uncertain: "待核",
    sent: "送出",
    received: "接收",
    read: "读到",
    heard: "听到",
    witnessed: "目击",
    missed: "本次未接收",
    believed: "相信",
    withdrawn: "不再相信",
    misbelief: "误信",
    guess: "猜测",
    lie: "谎言",
    probe: "试探",
    claim: "对外说法",
    forgotten: "遗忘",
    corrected: "纠正",
    knows: "知情",
  }),
);

export function recordState(item: MemoryRecord) {
  // An author's free-text judgment can itself be an English code.
  if (
    !item.state ||
    item.source === "author" ||
    (item.author_corrected && !item.system_state)
  )
    return item.state;
  return states.get(item.state) ?? item.state;
}

export function recordDetails(item: MemoryRecord) {
  const kind = recordKind(item.kind);
  const state = recordState(item);
  const inferred =
    !item.author_corrected &&
    (item.source === "model" ||
      item.source === "local" ||
      item.source === "comparison") &&
    kind !== "实写推断";
  return [
    kind,
    state === kind && !item.author_corrected ? undefined : state,
    item.story_time,
    item.channel,
    inferred ? "系统推断" : undefined,
  ]
    .filter(Boolean)
    .join("　");
}
