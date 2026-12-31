import { useState } from "react";
import { chapterName } from "./api";
import { Dialog, Notice, useTask } from "./ui";
import { cite } from "./text";
import type { MaterialsProps } from "./Materials";
import type { Memory } from "./memory";

const captions = {
  person: "新增人物",
  relation: "新增关系",
  thread: "新增故事线",
  thread_event: "新增事件",
};
type Kind = keyof typeof captions;
const eventKinds = {
  mention: "提及",
  advance: "推进",
  pause: "暂停",
  action: "行动",
  information: "新信息",
  consequence: "后果",
  cross: "交叉影响",
  payoff: "兑现",
};
export function CreateRecord({
  kind,
  personId,
  memory,
  chapter,
  selection,
  correct,
  catalog,
  created,
}: MaterialsProps & {
  kind: Kind;
  personId?: string;
  memory: Memory;
  created: () => void;
}) {
  const [open, setOpen] = useState(false);
  const task = useTask();
  const label = captions[kind];
  const people = memory.people.map((p) => (
    <option key={p.id} value={p.id}>
      {p.name}
      {p.faction && " · " + p.faction}
      {p.aliases.length ? " · " + p.aliases.join("、") : ""}
    </option>
  ));
  const disabled =
    (kind === "relation" && memory.people.length < 2) ||
    (kind === "thread_event" && !memory.threads.length);
  return (
    <>
      <button disabled={disabled} onClick={() => setOpen(true)}>
        {label}
      </button>
      {open && (
        <Dialog title={label} close={() => setOpen(false)}>
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault();
              const form = new FormData(e.currentTarget);
              const { useText, aliases, ...fields } = Object.fromEntries(form);
              void task.run(async () => {
                if (kind === "relation" && fields.source === fields.target)
                  throw new Error("请选择两个不同的人物");
                const changes = {
                  kind,
                  action: "create",
                  ...fields,
                  ...(kind === "person"
                    ? {
                        aliases: String(aliases)
                          .split(/[、,，]/u)
                          .map((n) => n.trim())
                          .filter(Boolean),
                      }
                    : {}),
                  ...(selection && useText
                    ? {
                        evidence: cite(
                          chapter,
                          chapter.id,
                          chapter.version,
                          selection,
                        ),
                      }
                    : {}),
                };
                if (
                  kind === "thread_event" &&
                  useText &&
                  fields.chapter_id !== chapter.id
                )
                  throw new Error("选段只可用于它所在的章节");
                await correct(changes);
                setOpen(false);
                created();
              });
            }}
          >
            {kind === "person" && (
              <>
                <label>
                  姓名
                  <input name="name" required maxLength={256} />
                </label>
                <label>
                  别名
                  <input name="aliases" placeholder="多个别名用顿号分隔" />
                </label>
                <label>
                  所属势力
                  <input name="faction" />
                </label>
              </>
            )}
            {kind === "relation" && (
              <>
                <div className="columns">
                  <label>
                    从
                    <select name="source" defaultValue={personId}>
                      {people}
                    </select>
                  </label>
                  <label>
                    指向
                    <select
                      name="target"
                      defaultValue={
                        memory.people.find((p) => p.id !== personId)?.id
                      }
                    >
                      {people}
                    </select>
                  </label>
                </div>
                <label>
                  关系
                  <input name="label" required maxLength={256} />
                </label>
                <label>
                  表里
                  <select name="visibility">
                    <option>公开</option>
                    <option>私下</option>
                    <option>未知</option>
                  </select>
                </label>
                <label>
                  动机
                  <input name="motive" />
                </label>
                <label>
                  代价
                  <input name="cost" />
                </label>
              </>
            )}
            {kind === "thread" && (
              <>
                <label>
                  故事线名称
                  <input required name="title" maxLength={256} />
                </label>
                <label>
                  类型
                  <select name="category">
                    {["主线", "支线", "成长线", "感情线", "暗线"].map(
                      (name) => (
                        <option key={name}>{name}</option>
                      ),
                    )}
                  </select>
                </label>
                <label>
                  目标
                  <input name="goal" />
                </label>
              </>
            )}
            {kind === "thread_event" && (
              <>
                <label>
                  所属故事线
                  <select name="thread_id">
                    {memory.threads.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.title}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  事件名称
                  <input name="title" required maxLength={256} />
                </label>
                <label>
                  事件性质
                  <select name="event_kind">
                    {Object.entries(eventKinds).map(([k, v]) => (
                      <option value={k} key={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  发生章节
                  <select name="chapter_id" defaultValue={chapter.id}>
                    {catalog.chapters.map((c) => (
                      <option key={c.id} value={c.id}>
                        {chapterName(catalog, c.id)} · {c.title}
                      </option>
                    ))}
                  </select>
                </label>
              </>
            )}
            <label>
              说明
              <textarea name="summary" />
            </label>
            {kind !== "thread" && selection && (
              <details>
                <summary>标注原文</summary>
                <blockquote>{selection.text}</blockquote>
                <label>
                  <input name="useText" type="checkbox" />
                  关联本章选段
                </label>
              </details>
            )}
            <Notice>{task.error}</Notice>
            <button disabled={task.busy} className="primary">
              保存
            </button>
          </form>
        </Dialog>
      )}
    </>
  );
}
