import { recordDetails, recordState } from "./recordLabels";
import { useProfileDraft } from "./profileDraft";
import { useEffect, useState, useId } from "react";
import {
  api,
  bookPath,
  chapterName,
  type Catalog,
  type Chapter,
  type Profile,
} from "./api";
import { type Memory, type MemoryRecord, type MemoryProps } from "./memory";
import { Quotes } from "./Report";
import { FileText, Notice, useTask } from "./ui";
import { cite, type Selection } from "./text";
import { summarySchema } from "./review";

export interface MaterialsProps extends Omit<
  MemoryProps,
  "memory" | "correct" | "review"
> {
  memory?: Memory;
  correct: (changes: object, consent?: boolean) => Promise<void>;
  review: (
    scope: "outline" | "character" | "storyline",
    subject?: string,
    person?: Memory["people"][number],
  ) => void;
  refresh: () => Promise<Catalog>;
  chapter: Chapter;
  selection?: Selection;
}
const fields: Record<keyof Profile, string> = {
  goal: "创作目标",
  outline: "构思或大纲与出场条件",
  characters: "人物设定",
  genre: "题材",
  audience: "目标读者",
  platform: "连载平台",
  criteria: "自定评价标准",
};
type PlanProps = Pick<
  MaterialsProps,
  "review" | "refresh" | "catalog" | "memory" | "jump"
> &
  Partial<Pick<MaterialsProps, "chapterId" | "correct">>;
export function Outline(props: PlanProps) {
  const { catalog, memory, refresh, chapterId } = props;
  const formId = useId();
  const { profile, base, update, save, task, success, dirty } =
    useProfileDraft();
  const [scope, setScope] = useState("");
  const [goalPage, setGoalPage] = useState(0);
  const goals = memory?.goals.filter((g) =>
    !scope && g.kind === "实写推断"
      ? true
      : scope.startsWith("person:")
        ? g.person_id === scope.slice(7)
        : !g.person_id && (g.chapter_id ?? "") === scope,
  );
  const pageSize = 24;
  const pages = Math.ceil((goals?.length ?? 0) / pageSize);
  const page = Math.max(0, Math.min(goalPage, pages - 1));
  const correct = props.correct;
  return (
    <>
      <div className="planActions">
        <div className="spread">
          <h2>大纲与目标</h2>
          <div className="wrap">
            <button className="primary" form={formId} disabled={task.busy}>
              {task.busy
                ? "正在保存提交时的资料…"
                : success
                  ? "已保存 · 版本 " + base
                  : "保存目标与大纲"}
            </button>
            <button
              className="green"
              disabled={
                dirty ||
                task.busy ||
                !catalog.profile.outline.trim() ||
                JSON.stringify(profile) !== JSON.stringify(catalog.profile)
              }
              onClick={() => props.review("outline")}
            >
              审阅大纲
            </button>
          </div>
        </div>
        {dirty && (
          <small>当前输入尚未保存，离开此面板后仍保留在本作品中。</small>
        )}
        <Notice>{task.error}</Notice>
      </div>
      <div className="columns materials">
        <form
          id={formId}
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            void save(refresh);
          }}
        >
          <small>作者提供 · 可只写一句想法，其他内容留空</small>
          {(Object.keys(fields) as (keyof Profile)[]).map((field) => (
            <div key={field}>
              <label>
                {fields[field]}
                {["genre", "audience", "platform"].includes(field) ? (
                  <input
                    aria-label={fields[field]}
                    value={profile[field]}
                    onChange={(e) => update(field, e.target.value)}
                  />
                ) : (
                  <textarea
                    rows={field === "outline" ? 6 : 3}
                    aria-label={fields[field]}
                    value={profile[field]}
                    onChange={(e) => update(field, e.target.value)}
                  />
                )}
              </label>
              {["outline", "characters"].includes(field) && (
                <FileText
                  label={fields[field] + " · 从 TXT 读取"}
                  read={(text) =>
                    update(
                      field,
                      profile[field] ? profile[field] + "\n" + text : text,
                    )
                  }
                />
              )}
            </div>
          ))}
        </form>
        <section className="stack planCompare">
          <h3>计划与实写</h3>
          <small>计划和已写剧情分别记录。下方只展示已有资料及其证据。</small>
          <select
            aria-label="对照范围"
            value={scope}
            onChange={(e) => {
              setScope(e.target.value);
              setGoalPage(0);
            }}
          >
            <option value="">全书</option>
            {memory?.people.map((p) => (
              <option key={p.id} value={"person:" + p.id}>
                人物 · {p.name} {p.faction}
              </option>
            ))}
            {catalog.chapters.map((c) => (
              <option key={c.id} value={c.id}>
                {c.id === chapterId
                  ? "本章 · "
                  : chapterName(catalog, c.id) + " · "}
                {c.title}
              </option>
            ))}
          </select>
          {pages > 1 && (
            <nav className="wrap" aria-label="目标与推断分页">
              <button disabled={!page} onClick={() => setGoalPage(page - 1)}>
                上一页
              </button>
              <span>
                {page + 1} / {pages}
              </span>
              <button
                disabled={page + 1 === pages}
                onClick={() => setGoalPage(page + 1)}
              >
                下一页
              </button>
            </nav>
          )}
          {correct &&
            goals
              ?.slice(page * pageSize, (page + 1) * pageSize)
              .map((g) => (
                <RecordCard
                  key={g.id}
                  {...props}
                  correct={correct}
                  kind="goals"
                  item={g}
                />
              ))}
          {!goals?.length && (
            <p>
              {catalog.chapters.length
                ? "暂无已核对的实写记录。"
                : "还没有正文。先保存构思或大纲，即可单独审阅。"}
            </p>
          )}
          {memory && correct && (
            <EditRecord
              key={scope}
              {...props}
              correct={correct}
              kind="goals"
              scope={scope}
            />
          )}
        </section>
      </div>
    </>
  );
}

type RecordProps = Pick<MaterialsProps, "catalog" | "correct" | "jump"> & {
  kind: "goals" | "events" | "world" | "alerts" | "knowledge";
  item?: MemoryRecord;
  scope?: string;
};
export function EditRecord({ kind, item, correct, scope }: RecordProps) {
  const task = useTask();
  const [done, setDone] = useState(false);
  const state = item && recordState(item);
  return (
    <details>
      <summary>{item ? "校正" : "补充记录"}</summary>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          const fields = new FormData(e.currentTarget);
          const retainedState = fields.get("state") === state && item?.state;
          if (retainedState) fields.set("state", retainedState);
          void task.run(async () => {
            await correct({
              kind,
              id: item?.id,
              action: item ? "edit" : "create",
              ...(retainedState ? { keep_state: true } : {}),
              ...(scope?.startsWith("person:")
                ? { person_id: scope.slice(7) }
                : { chapter_id: scope || undefined }),
              ...Object.fromEntries(fields),
            });
            setDone(true);
          });
        }}
      >
        <label>
          名称
          <input name="title" required defaultValue={item?.title} />
        </label>
        <label>
          说明
          <textarea name="summary" required defaultValue={item?.summary} />
        </label>
        <label>
          作者判断
          <input name="state" defaultValue={state} />
        </label>
        {kind === "events" && (
          <label>
            故事时间
            <input name="story_time" defaultValue={item?.story_time} />
          </label>
        )}
        <Notice>{task.error}</Notice>
        <button disabled={task.busy} className="primary">
          {done ? "已保存" : "保存"}
        </button>
      </form>
    </details>
  );
}
function DismissInference({
  item,
  correct,
}: Pick<RecordProps, "correct"> & { item: MemoryRecord }) {
  const dismissal = useTask();
  return (
    <>
      <button
        type="button"
        disabled={dismissal.busy}
        onClick={() => {
          if (
            confirm(
              `移除这条实写推断“${item.title}”？正文和你填写的目标、大纲都会保留。`,
            )
          )
            void dismissal.run(() =>
              correct({
                kind: "goals",
                id: item.id,
                action: "dismiss",
              }),
            );
        }}
      >
        {dismissal.busy ? "正在移除…" : "移除推断"}
      </button>
      <Notice>{dismissal.error}</Notice>
    </>
  );
}
export function RecordCard(props: RecordProps & { item: MemoryRecord }) {
  const { item } = props;
  return (
    <article className="entry">
      <small>{recordDetails(item)}</small>
      <h3>{item.title}</h3>
      {item.summary !== item.title && <p>{item.summary}</p>}
      {item.reason && <p>{item.reason}</p>}
      <Quotes {...props} items={item.evidence} />
      {item.counter?.length ? (
        <>
          <h4>反证</h4>
          <Quotes {...props} items={item.counter} />
        </>
      ) : null}
      <EditRecord {...props} />
      {props.kind === "goals" && item.kind === "实写推断" && (
        <DismissInference item={item} correct={props.correct} />
      )}
    </article>
  );
}
export function World(props: MaterialsProps) {
  const [order, setOrder] = useState("行文顺序");
  const { memory } = props;
  if (!memory) return null;
  const events = [...memory.events];
  if (order === "故事顺序")
    events.sort(
      (a, b) => (a.story_order ?? Infinity) - (b.story_order ?? Infinity),
    );
  return (
    <div className="columns materials">
      <section>
        <h2>世界与规则</h2>
        {memory.world.map((item) => (
          <RecordCard {...props} key={item.id} item={item} kind="world" />
        ))}
        <EditRecord {...props} kind="world" />
      </section>
      <section>
        <div className="spread">
          <h2>时间线</h2>
          <select value={order} onChange={(e) => setOrder(e.target.value)}>
            <option>行文顺序</option>
            <option>故事顺序</option>
          </select>
        </div>
        {events.map((item) => (
          <RecordCard {...props} key={item.id} item={item} kind="events" />
        ))}
        <EditRecord {...props} kind="events" />
      </section>
    </div>
  );
}
const status: Record<string, string> = {
  planned: "计划",
  planted: "待回收",
  advanced: "已推进",
  partial: "部分兑现",
  paid: "已回收",
};
export function Hooks(
  props: MaterialsProps & { ids: Set<string>; query: string },
) {
  const { catalog, selection, memory, correct, chapter } = props;
  const task = useTask();
  const [filter, setFilter] = useState("全部");
  if (!memory) return null;
  const hooks = memory.hooks.filter(
    (h) =>
      (!props.ids.size ||
        h.evidence.some((e) => props.ids.has(e.chapter_id!)) ||
        props.ids.has(h.planned_chapter_id!)) &&
      (h.title + h.summary).includes(props.query),
  );
  const visible = hooks.filter(
    (h) =>
      filter === "全部" ||
      (filter === "我关注的" && h.followed) ||
      (filter === "延后或留白" && h.reminder && h.reminder !== "normal") ||
      filter === status[h.state],
  );
  return (
    <>
      <nav className="wrap">
        {["全部", "我关注的", "待回收", "部分兑现", "已回收", "延后或留白"].map(
          (n) => (
            <button
              className={filter === n ? "active" : ""}
              onClick={() => setFilter(n)}
              key={n}
            >
              {n}
              {n === "全部" ? " " + hooks.length : ""}
            </button>
          ),
        )}
      </nav>
      <Notice>{task.error}</Notice>
      <div className="hookRow muted">
        <span>伏笔</span>
        <span>埋下</span>
        <span>最近触及</span>
        <span>计划回收</span>
        <span>进展</span>
        <span>关联故事线</span>
      </div>
      {visible.map((h) => {
        const change = (action: string, fields?: object) =>
          correct({ kind: "hook", id: h.id, action, ...fields });
        const first = h.evidence[0],
          last = h.evidence.at(-1);
        return (
          <details key={h.id} className="hookItem">
            <summary className="hookRow">
              <b>
                {h.followed ? "★ " : ""}
                {h.title}
              </b>
              <span>
                {first ? chapterName(catalog, first.chapter_id) : "—"}
              </span>
              <span>{last ? chapterName(catalog, last.chapter_id) : "—"}</span>
              <span>
                {h.planned_chapter_id
                  ? chapterName(catalog, h.planned_chapter_id)
                  : "未安排"}
              </span>
              <span>
                {status[h.state] ?? h.state}
                {h.reminder === "open"
                  ? " · 留白"
                  : h.reminder === "defer"
                    ? " · 延后"
                    : ""}
              </span>
              <span>
                {memory.threads.find((t) => t.id === h.thread_id)?.title ?? "—"}
              </span>
            </summary>
            <div className="columns">
              <section>
                <p>{h.summary}</p>
                <Quotes {...props} items={h.evidence} />
                <div className="wrap">
                  <button
                    onClick={() =>
                      void task.run(() =>
                        change("follow", { followed: !h.followed }),
                      )
                    }
                  >
                    {h.followed ? "取消关注" : "关注"}
                  </button>
                  <button onClick={() => void task.run(() => change("open"))}>
                    留白
                  </button>
                  <button
                    onClick={() => void task.run(() => change("restore"))}
                  >
                    恢复提醒
                  </button>
                </div>
              </section>
              <form
                className="stack"
                onSubmit={(e) => {
                  e.preventDefault();
                  const form = new FormData(e.currentTarget);
                  const action = String(form.get("action"));
                  const planned_chapter_id = form.get("planned") || null;
                  void task.run(async () => {
                    if (action === "defer")
                      return change(action, {
                        remind_on: form.get("remind") || undefined,
                        planned_chapter_id: planned_chapter_id || undefined,
                      });
                    if (action === "edit")
                      return change(action, {
                        title: form.get("title"),
                        summary: form.get("summary"),
                        planned_chapter_id,
                        thread_id: form.get("thread") || null,
                        deadline: form.get("deadline"),
                      });
                    if (!selection) throw new Error("请先在正文选中回收的原句");
                    return change(action, {
                      summary: form.get("summary"),
                      evidence: cite(
                        chapter,
                        chapter.id,
                        chapter.version,
                        selection,
                      ),
                    });
                  });
                }}
              >
                <input
                  name="title"
                  aria-label="伏笔名称"
                  defaultValue={h.title}
                />
                <textarea
                  name="summary"
                  aria-label="伏笔说明"
                  defaultValue={h.summary}
                />
                <label>
                  关联故事线
                  <select name="thread" defaultValue={h.thread_id}>
                    <option value="">无</option>
                    {memory.threads.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.title}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  计划回收
                  <select name="planned" defaultValue={h.planned_chapter_id}>
                    <option value="">未定</option>
                    {catalog.chapters.map((c) => (
                      <option key={c.id} value={c.id}>
                        {chapterName(catalog, c.id)}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  故事内期限
                  <input name="deadline" defaultValue={h.deadline} />
                </label>
                <label>
                  提醒日
                  <input type="date" name="remind" defaultValue={h.remind_on} />
                </label>
                <select name="action" aria-label="处理伏笔">
                  <option value="edit">校正</option>
                  <option value="defer">延后提醒</option>
                  <option value="partial">以选段标记部分兑现</option>
                  <option value="paid">以选段标记全部回收</option>
                </select>
                <button className="primary" disabled={task.busy}>
                  保存
                </button>
              </form>
            </div>
          </details>
        );
      })}
      {!visible.length && <small>当前范围暂无匹配的伏笔。</small>}
    </>
  );
}

export function Progress(props: MaterialsProps) {
  const { catalog, memory, correct } = props;
  const [reviews, setReviews] = useState<string>();
  const task = useTask();
  useEffect(() => {
    void task.run(async () => {
      const reports = await api(
        bookPath(catalog.id) + "/reviews",
        summarySchema.array(),
      );
      setReviews(
        reports.filter((r) => r.status === "complete").length +
          " / " +
          reports.length +
          " 次",
      );
    });
  }, [catalog.revision]);
  return (
    <section className="stack">
      <h2>整理情况</h2>
      <p>原文已入库　{catalog.chapters.length} 章</p>
      {catalog.imports.map((i) => (
        <div key={i.id}>
          <strong>
            {i.filename} · {i.chapter_count} 章
          </strong>
          {i.warnings.map((s, i) => (
            <Notice key={i}>{s}</Notice>
          ))}
        </div>
      ))}
      <p>
        整理覆盖　
        {memory
          ? memory.progress.done +
            " / " +
            memory.progress.total +
            " · 待处理 " +
            memory.progress.pending +
            " · 失败 " +
            memory.progress.failed
          : "暂无回执"}
      </p>
      {memory && (
        <p>
          其中模型已读　{memory.progress.model_done} / {memory.progress.total}{" "}
          章
        </p>
      )}
      <p>报告已完成　{reviews ?? "暂无回执"}</p>
      <Notice>{task.error}</Notice>
      {memory && (
        <>
          <div>
            {memory.progress.gaps.map((s, i) => (
              <Notice key={i}>{s}</Notice>
            ))}
          </div>
          <p>{memory.summary}</p>
          {memory.questions.map((q, i) => (
            <p key={i}>{q}</p>
          ))}
          <h3>本书自动整理授权</h3>
          <p>
            开启后，服务端配置的模型可分批处理本书内容，累计可能覆盖全书，并可能产生费用。撤销后不再发起新的自动整理请求。正文保存和原文搜索不受影响。
          </p>
          <button
            className="primary"
            disabled={task.busy}
            onClick={() =>
              void task.run(async () => {
                if (
                  memory.model_enabled ||
                  confirm("允许本书逐章外发给已配置的模型并承担相应用量？")
                )
                  await correct({ enabled: !memory.model_enabled }, true);
              })
            }
          >
            {memory.model_enabled ? "撤销授权" : "授权自动整理"}
          </button>
        </>
      )}
      {memory?.alerts.map((item) => (
        <RecordCard {...props} key={item.id} kind="alerts" item={item} />
      ))}
    </section>
  );
}
