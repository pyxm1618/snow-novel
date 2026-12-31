import { Dialog, useTask, Notice } from "./ui";

export interface Unapplied {
  changes: object;
  revision: number;
  version: number;
  reason: string;
}
const labels: Record<string, string> = {
  id: "记录编号",
  kind: "类型",
  action: "操作",
  title: "名称",
  name: "姓名",
  faction: "势力",
  summary: "说明",
  aliases: "别名",
  channel: "渠道",
  state: "状态",
  deadline: "故事内期限",
  remind_on: "提醒日",
  motive: "动机",
  label: "关系",
  cost: "代价",
  visibility: "表里",
  source: "起点",
  target: "终点",
  person_id: "人物",
  thread_id: "故事线",
  evidence: "原稿依据",
  goal: "目标",
  category: "类型",
  event_kind: "事件性质",
  chapter_id: "章节",
};
export function ConflictDraft({
  draft,
  check,
  close,
}: {
  draft: Unapplied;
  check: () => Promise<void>;
  close: () => void;
}) {
  const task = useTask();
  const lines = Object.entries(draft.changes)
    .filter(([, v]) => v !== undefined)
    .map(([k, v]) => {
      const value = Array.isArray(v)
        ? v
            .map((item) => (typeof item === "string" ? item : item.quote))
            .join("、")
        : String(v ?? "清空");
      return (labels[k] ?? k) + "　" + value;
    });
  return (
    <Dialog title="校正未保存" close={close}>
      <div className="stack">
        <Notice>{draft.reason}</Notice>
        <p>
          本次依据的稿件版为 {draft.revision}，整理版为 {draft.version}
          。请先核对最新资料，再决定是否重新填写。下方保留本次输入。
        </p>
        <textarea
          aria-label="本次未保存的输入"
          readOnly
          value={lines.join("\n")}
          rows={9}
          onFocus={(e) => e.target.select()}
        />
        <Notice>{task.error}</Notice>
        <button
          className="primary"
          disabled={task.busy}
          onClick={() =>
            void task.run(async () => {
              await check();
              close();
            })
          }
        >
          重新读取资料
        </button>
      </div>
    </Dialog>
  );
}
