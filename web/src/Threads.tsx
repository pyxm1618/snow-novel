import { useState } from "react";
import { chapterName, type Catalog, type Entry } from "./api";
import { chapterPositions } from "./graph";
import type { MemoryRecord, Thread, ThreadProps } from "./memory";
import { Quotes } from "./Report";
import { Dialog, Notice, useTask } from "./ui";
import "./threads.css";

const labels: Record<string, string> = {
  mention: "提及",
  advance: "推进",
  pause: "暂停",
  action: "行动",
  information: "新信息",
  consequence: "后果",
  cross: "交叉影响",
  payoff: "兑现",
};
const substantive = new Set([
  "advance",
  "action",
  "information",
  "consequence",
  "cross",
  "payoff",
]);
const chapterOf = (event: MemoryRecord) =>
  event.chapter_id ?? event.evidence[0]?.chapter_id;
interface Band {
  title: string;
  first: number;
  last: number;
}
export function bandsFor(catalog: Catalog, chapters: Entry[]) {
  const offset =
    catalog.chapters.findIndex((c) => c.id === chapters[0]?.id) + 1;
  const volumes = new Map(catalog.volumes.map((v) => [v.id, v.title]));
  const bands: Band[] = [];
  let last: Entry | undefined;
  for (const [i, c] of chapters.entries()) {
    if (!last || last.volume_id !== c.volume_id)
      bands.push({
        title: c.volume_id
          ? (volumes.get(c.volume_id) ?? "卷名待核")
          : "未分卷",
        first: i + offset,
        last: i + offset,
      });
    else bands[bands.length - 1].last = i + offset;
    last = c;
  }
  if (bands.length !== 1) return bands;
  const width = Math.ceil(chapters.length / 12);
  const slices: Band[] = [];
  for (let i = 0; i < chapters.length; i += width) {
    const first = offset + i,
      last = offset + Math.min(chapters.length - 1, i + width - 1);
    slices.push({
      title: first === last ? "第" + first + "章" : first + "–" + last,
      first,
      last,
    });
  }
  return slices;
}
interface Located {
  item: MemoryRecord;
  n?: number;
}
export function activity(
  thread: Thread,
  positions: Map<string, number>,
  bands: Band[],
  all: boolean,
) {
  const events: Located[] = thread.events
    .map((item) => ({ item, n: positions.get(chapterOf(item) ?? "") }))
    .filter(
      ({ n }) =>
        all || (!!n && n >= bands[0]?.first && n <= bands.at(-1)!.last),
    )
    .sort((a, b) => (a.n ?? Infinity) - (b.n ?? Infinity));
  const cells = Array.from({ length: bands.length }, () => [] as Located[]);
  let index = 0;
  let recent: number | undefined;
  let mentions = 0;
  let paused = false;
  for (const event of events) {
    if (!event.n) continue;
    while (index < bands.length && bands[index].last < event.n) index++;
    cells[index]?.push(event);
    if (substantive.has(event.item.kind)) {
      recent = event.n;
      mentions = 0;
      paused = false;
    } else if (event.item.kind === "mention") mentions++;
    else if (event.item.kind === "pause") paused = true;
  }
  const status = paused
    ? "已暂停"
    : mentions
      ? "仅提及 " + mentions + " 次"
      : recent
        ? "有推进"
        : "待核";
  return { events, cells, recent, status, thread, mentions, paused };
}

export interface ThreadView {
  id?: string;
  compare: string[];
  band?: number;
  column?: boolean;
}
interface Props extends ThreadProps {
  view: ThreadView;
  update: (view: ThreadView) => void;
  threads: Thread[];
  chapters: Entry[];
  all: boolean;
}
type Edit = {
  mode: "校正故事线" | "合并故事线" | "拆分故事线" | "校正事件";
  thread: Thread;
  event?: MemoryRecord;
};
function EditLine({
  props,
  edit,
  close,
}: {
  props: Props;
  edit: Edit;
  close: () => void;
}) {
  const { thread, mode, event } = edit;
  const { memory, catalog } = props;
  const task = useTask();
  const [version] = useState([memory.revision, memory.memory_version]);
  const stale =
    memory.revision !== version[0] || memory.memory_version !== version[1];
  const merge = mode === "合并故事线",
    split = mode === "拆分故事线";
  const options = merge
    ? memory.threads.filter((t) => t.id !== thread.id)
    : thread.events;
  async function save(fields: FormData) {
    const text = (name: string) => String(fields.get(name) ?? "").trim();
    const title = text("title");
    const ids = fields.getAll("ids").map(String);
    if ((merge || split) && !ids.length) throw new Error("请选择要调整的记录");
    if (split && ids.length >= thread.events.length)
      throw new Error("原故事线至少保留一个事件");
    if (event)
      await props.correct({
        kind: "thread_event",
        action: "edit",
        id: event.id,
        thread_id: text("thread_id"),
        event_kind: text("event_kind"),
        summary: text("summary"),
      });
    else
      await props.correct({
        kind: "thread",
        id: thread.id,
        title,
        ...(merge
          ? { action: "merge", ids }
          : split
            ? { action: "split", event_ids: ids }
            : {
                action: "edit",
                goal: text("goal"),
                summary: text("summary"),
                state: text("state"),
                category: text("category"),
              }),
      });
    props.update({
      ...props.view,
      id: thread.id,
      compare: merge ? [] : props.view.compare,
    });
    close();
  }
  return (
    <Dialog title={mode} close={close}>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          const fields = new FormData(e.currentTarget);
          void task.run(() => save(fields));
        }}
      >
        {event ? (
          <>
            <label>
              所属故事线
              <select name="thread_id" defaultValue={thread.id}>
                {memory.threads.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.title} · {t.kind}
                  </option>
                ))}
              </select>
            </label>
            <label>
              事件类型
              <select
                name="event_kind"
                defaultValue={labels[event.kind] ? event.kind : ""}
                required
              >
                <option value="">请选择</option>
                {Object.entries(labels).map(([kind, name]) => (
                  <option value={kind} key={kind}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              事件说明
              <textarea name="summary" defaultValue={event.summary} />
            </label>
          </>
        ) : (
          <>
            <label>
              {split ? "新线名称" : merge ? "合并后名称" : "名称"}
              <input
                required
                name="title"
                defaultValue={split ? "" : thread.title}
              />
            </label>
            {merge || split ? (
              <>
                <p>
                  {merge
                    ? "下列所选故事线的全部事件和关联伏笔将归入「" +
                      thread.title +
                      "」。"
                    : "从「" + thread.title + "」全线选出要移至新线的事件。"}
                </p>
                <div className="threadOptions">
                  {options.map((o) => (
                    <label className="entry" key={o.id}>
                      <input
                        type="checkbox"
                        name="ids"
                        value={o.id}
                        defaultChecked={
                          merge && props.view.compare.includes(o.id)
                        }
                      />
                      {"events" in o
                        ? o.kind + " · " + o.title
                        : (chapterOf(o)
                            ? chapterName(catalog, chapterOf(o)!)
                            : "未定位") +
                          " · " +
                          (labels[o.kind] ?? o.kind)}
                      　{o.summary}
                    </label>
                  ))}
                </div>
              </>
            ) : (
              <>
                <label>
                  类型
                  <select name="category" defaultValue={thread.kind}>
                    {[
                      ...new Set([
                        thread.kind,
                        "主线",
                        "支线",
                        "成长线",
                        "感情线",
                        "暗线",
                        "候选线",
                      ]),
                    ].map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </label>
                <label>
                  核心目标
                  <input name="goal" defaultValue={thread.goal} />
                </label>
                <label>
                  状态
                  <input name="state" defaultValue={thread.state} required />
                </label>
                <label>
                  概述
                  <textarea name="summary" defaultValue={thread.summary} />
                </label>
              </>
            )}
          </>
        )}
        <Notice>{stale ? "资料已更新，请关闭后重新核对。" : task.error}</Notice>
        <button className="primary" disabled={stale || task.busy}>
          {task.busy
            ? "正在保存…"
            : merge
              ? "确认合并"
              : split
                ? "确认拆分"
                : "保存校正"}
        </button>
      </form>
    </Dialog>
  );
}

function Detail({
  props,
  row,
  items,
  edit,
}: {
  props: Props;
  row: ReturnType<typeof activity>;
  items: Located[];
  edit: (edit: Edit) => void;
}) {
  const { thread } = row;
  const { memory, review, jump, all } = props;
  const alerts = memory.alerts.filter((a) => a.scope_id === thread.id);
  return (
    <article>
      <div className="wrap">
        <h2>{thread.title}</h2>
        <button
          className="green"
          onClick={() => review("storyline", thread.title)}
        >
          审阅故事线 ↗
        </button>
        <button onClick={() => edit({ mode: "校正故事线", thread })}>
          校正故事线
        </button>
        {memory.threads.length > 1 && (
          <button onClick={() => edit({ mode: "合并故事线", thread })}>
            合并
          </button>
        )}
        {thread.events.length > 1 && (
          <button onClick={() => edit({ mode: "拆分故事线", thread })}>
            拆分
          </button>
        )}
      </div>
      {all && (
        <small>
          {[
            thread.goal && "目标　" + thread.goal,
            ...(thread.people ?? []),
            thread.state,
          ]
            .filter(Boolean)
            .join("　·　")}
        </small>
      )}
      {all &&
        alerts.map((a) => (
          <details className="threadAlert" key={a.id}>
            <summary>
              {a.title}　{a.summary}
            </summary>
            <p>{a.reason}</p>
            <Quotes {...props} items={a.evidence} />
            {a.counter?.length ? (
              <>
                <h4>反证</h4>
                <Quotes {...props} items={a.counter} />
              </>
            ) : null}
          </details>
        ))}
      {all &&
        thread.summary &&
        !items.some(({ item }) => item.summary === thread.summary) && (
          <p>{thread.summary}</p>
        )}
      {!items.length && <small>所选范围暂无已定位事件。</small>}
      {items.map(({ item, n }) => {
        const [quote, ...others] = item.evidence;
        return (
          <div className="lineEvent" key={item.id}>
            {quote ? (
              <button className="green" onClick={() => jump(quote)}>
                {chapterName(props.catalog, quote.chapter_id)} ↗
              </button>
            ) : (
              <span>{n ? "第" + n + "章" : "未定位"}</span>
            )}
            <span>{labels[item.kind] ?? item.kind}</span>
            <div>
              <p>{item.summary || item.title}</p>
              {[item.before, item.after, item.reason, item.cost].some(
                Boolean,
              ) && (
                <small>
                  {[
                    item.before && "此前　" + item.before,
                    item.after && "此后　" + item.after,
                    item.reason && "原因　" + item.reason,
                    item.cost && "代价　" + item.cost,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </small>
              )}
              {quote && item.summary !== quote.quote && (
                <button className="eventQuote" onClick={() => jump(quote)}>
                  “{quote.quote}”
                </button>
              )}
              <Quotes {...props} items={others} />
              {!!item.counter?.length && (
                <>
                  <h4>反证</h4>
                  <Quotes {...props} items={item.counter} />
                </>
              )}
            </div>
            <button
              onClick={() => edit({ mode: "校正事件", thread, event: item })}
            >
              校正事件
            </button>
          </div>
        );
      })}
    </article>
  );
}

export default function Threads(props: Props) {
  const { view, update, threads, chapters, catalog, all, memory } = props;
  const [edit, setEdit] = useState<Edit>();
  const bands = bandsFor(catalog, chapters);
  const positions = chapterPositions(catalog);
  const rows = threads.map((t) => activity(t, positions, bands, all));
  if (!rows.length)
    return <div className="empty">当前范围暂无匹配的故事线。</div>;
  const checked = view.compare.filter((id) => threads.some((t) => t.id === id));
  const chosen = rows.find((r) => r.thread.id === view.id) ?? rows[0];
  const index = view.band;
  const selected = index === undefined ? undefined : bands[index];
  const comparing = checked.length >= 2;
  const cols = comparing
    ? rows.filter((r) => checked.includes(r.thread.id))
    : view.column && selected
      ? rows.filter((r) => r.cells[index!].length)
      : [chosen];
  const positioned = cols.map((r) => ({
    row: r,
    items: selected ? r.cells[index!] : r.events,
  }));
  return (
    <div className="threadBook">
      <div className="threadMatrix">
        <table style={{ minWidth: 550 + bands.length * 50 }}>
          <thead>
            <tr>
              <th>故事线　{rows.length}</th>
              {bands.map((b, i) => (
                <th key={b.first}>
                  <button
                    className={index === i ? "active" : ""}
                    title={b.title + " · " + b.first + "–" + b.last + "章"}
                    onClick={() => update({ ...view, band: i, column: true })}
                  >
                    {b.title}
                  </button>
                </th>
              ))}
              <th>最近推进</th>
              <th>截至第{bands.at(-1)?.last}章</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(
              ({ thread: t, recent, cells, mentions, paused, status }) => {
                const on = checked.includes(t.id);
                const focus = (band?: number) =>
                  update({ ...view, id: t.id, band, column: false });
                const planned =
                  all &&
                  memory.alerts.some(
                    (a) => a.scope_id === t.id && a.kind === "plan",
                  );
                return (
                  <tr
                    key={t.id}
                    className={
                      on ||
                      (!comparing && !view.column && chosen.thread.id === t.id)
                        ? "lineFocus"
                        : ""
                    }
                  >
                    <td>
                      <div>
                        <input
                          type="checkbox"
                          aria-label={"对照" + t.title}
                          checked={on}
                          disabled={!on && checked.length >= 3}
                          onChange={() =>
                            update({
                              ...view,
                              column: false,
                              id: t.id,
                              compare: on
                                ? checked.filter((id) => id !== t.id)
                                : [...checked, t.id],
                            })
                          }
                        />
                        <button onClick={() => focus()} title={t.title}>
                          <small>{t.kind}</small>
                          <b>{t.title}</b>
                        </button>
                      </div>
                    </td>
                    {cells.map((events, i) => {
                      const kinds = new Set(events.map((e) => e.item.kind));
                      const title =
                        t.title +
                        " · " +
                        bands[i].title +
                        " · " +
                        events.length +
                        " 处";
                      return (
                        <td key={i}>
                          <button
                            aria-label={title}
                            title={title}
                            className={
                              "bandCell " + (index === i ? "bandOn" : "")
                            }
                            onClick={() => focus(i)}
                          >
                            {events.some((e) =>
                              substantive.has(e.item.kind),
                            ) && <i className="advance" />}
                            {kinds.has("mention") && <i className="mention" />}
                            {kinds.has("pause") && <i className="pause" />}
                          </button>
                        </td>
                      );
                    })}
                    <td>{recent ? "第" + recent + "章" : "未定位"}</td>
                    <td
                      className={
                        mentions || paused || planned ? "rust" : "green"
                      }
                    >
                      {planned ? "有暂停依据" : status}
                    </td>
                  </tr>
                );
              },
            )}
          </tbody>
        </table>
      </div>
      <div
        className="threadDetail"
        key={[view.id, index, view.column, checked.join(",")].join("-")}
      >
        {selected && (
          <div className="wrap">
            <b>
              {view.column && "同期故事线　"}
              {selected.title}　{selected.first}–{selected.last}章
            </b>
            <button
              className="green"
              onClick={() =>
                update({ ...view, band: undefined, column: false })
              }
            >
              查看全部时段
            </button>
          </div>
        )}
        <div
          className={comparing ? "compareLines" : ""}
          style={{
            gridTemplateColumns: "repeat(" + cols.length + ",minmax(0,1fr))",
          }}
        >
          {!cols.length && <small>这一时段暂无事件。</small>}
          {positioned.map(({ row, items }) => (
            <Detail
              key={row.thread.id}
              row={row}
              items={items}
              props={props}
              edit={setEdit}
            />
          ))}
        </div>
      </div>
      <div className="threadLegend spread">
        <div>
          {checked.length ? (
            <button onClick={() => update({ ...view, compare: [] })}>
              清除对照 · {checked.length}
            </button>
          ) : (
            "勾选 2–3 条对照"
          )}
        </div>
        <div className="wrap">
          <i className="advance" />
          推进
          <i className="mention" />
          提及
          <i className="pause" />
          暂停
        </div>
      </div>
      {edit && (
        <EditLine props={props} edit={edit} close={() => setEdit(undefined)} />
      )}
    </div>
  );
}
