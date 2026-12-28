import { useState } from "react";
import { chapterName } from "./api";
import type { GraphView, Pair, Stage } from "./graph";
import type { MemoryRecord, Person, Relation, RelationProps } from "./memory";
import { Quotes } from "./Report";
import { Dialog, Notice, useTask } from "./ui";

interface Props extends RelationProps {
  person: Person;
  pair?: Pair;
  view: GraphView;
  update: (fields: Partial<GraphView>) => void;
  center: (id: string) => void;
}

const states: Record<string, string> = {
  sent: "送出",
  received: "收到",
  read: "读到",
  heard: "听见",
  witnessed: "亲历",
  missed: "未听清或错过",
  believed: "相信",
  withdrawn: "不再相信",
  misbelief: "误信",
  guess: "猜测",
  lie: "谎言",
  probe: "试探",
  claim: "对外声称",
  forgotten: "遗忘",
  corrected: "已纠正",
  knows: "知情",
  uncertain: "未确定",
};
type Edit =
  | { kind: "档案" | "合并人物" | "拆回人物" }
  | { kind: "关系"; edge: Relation }
  | { kind: "认知"; item?: MemoryRecord };
function relationTitle(edge: Relation, props: Props) {
  const name = (id: string) =>
    id === props.person.id ? props.person.name : props.pair?.person.name;
  return name(edge.source) + " → " + name(edge.target);
}
function Correction({
  props,
  edit,
  close,
}: {
  props: Props;
  edit: Edit;
  close: () => void;
}) {
  const { person, memory, correct, catalog } = props;
  const task = useTask();
  const [term, search] = useState("");
  const [identity, setIdentity] = useState("");
  const [version] = useState([memory.revision, memory.memory_version]);
  const stale =
    version[0] !== memory.revision || version[1] !== memory.memory_version;
  const item = edit.kind === "认知" ? edit.item : undefined;
  const candidates =
    edit.kind === "拆回人物"
      ? (person.merged_from ?? [])
      : memory.people.filter((p) => p.id !== person.id);
  const label =
    edit.kind === "档案"
      ? "编辑档案"
      : edit.kind === "认知" && !item
        ? "补充认知"
        : edit.kind === "关系" || edit.kind === "认知"
          ? "校正" + edit.kind
          : edit.kind;
  async function save(fields: FormData) {
    const value = (key: string) => String(fields.get(key) ?? "").trim();
    if (edit.kind === "档案") {
      const aliases = Array.from(
        new Set(
          value("aliases")
            .split(/[、,，\n]/)
            .map((v) => v.trim())
            .filter(Boolean),
        ),
      );
      await correct({
        kind: "person",
        action: "edit",
        id: person.id,
        name: value("name"),
        aliases,
        faction: value("faction"),
        summary: value("summary"),
      });
    } else if (edit.kind === "合并人物" || edit.kind === "拆回人物") {
      if (!identity || !candidates.some((p) => p.id === identity))
        throw new Error("请先确认要调整的人物");
      await correct({
        kind: "person",
        action: edit.kind === "合并人物" ? "merge" : "split",
        id: person.id,
        ids: [identity],
      });
    } else if (edit.kind === "关系") {
      await correct({
        kind: "relation",
        action: "edit",
        id: edit.edge.id,
        label: value("label"),
        visibility: value("visibility"),
        summary: value("summary"),
        motive: value("motive"),
        cost: value("cost"),
      });
    } else {
      await correct({
        kind: "knowledge",
        id: item?.id,
        action: item ? "edit" : "create",
        person_id: person.id,
        title: value("title"),
        state: value("state"),
        chapter_id: value("chapter_id") || undefined,
        story_time: value("story_time"),
        channel: value("channel"),
        summary: value("summary"),
      });
    }
    close();
  }
  return (
    <Dialog title={label} close={close}>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          const fields = new FormData(e.currentTarget);
          void task.run(() => save(fields));
        }}
      >
        {edit.kind === "档案" && (
          <>
            <label>
              姓名
              <input name="name" required defaultValue={person.name} />
            </label>
            <label>
              别名（用顿号分隔）
              <input name="aliases" defaultValue={person.aliases.join("、")} />
            </label>
            <label>
              势力
              <input name="faction" defaultValue={person.faction} />
            </label>
            <label>
              人物小传
              <textarea name="summary" rows={5} defaultValue={person.summary} />
            </label>
          </>
        )}
        {(edit.kind === "合并人物" || edit.kind === "拆回人物") && (
          <>
            <p>
              {edit.kind === "合并人物"
                ? "所选身份将合并到「" + person.name + "」，可在档案中拆回。"
                : "按原始提及从「" + person.name + "」中恢复独立身份。"}
            </p>
            <input
              type="search"
              placeholder="查找姓名或别名"
              value={term}
              onChange={(e) => {
                search(e.target.value);
                setIdentity("");
              }}
            />
            <div className="identityList">
              {candidates.map((p) => {
                const other = memory.people.find((x) => x.id === p.id);
                if (
                  ![p.name, other?.faction, ...(other?.aliases ?? [])]
                    .join(" ")
                    .includes(term.trim())
                )
                  return null;
                const quote = other?.evidence[0];
                return (
                  <label key={p.id} className="entry">
                    <input
                      type="radio"
                      name="candidate"
                      required
                      checked={identity === p.id}
                      onChange={() => setIdentity(p.id)}
                    />{" "}
                    {p.name}　{other?.faction}　{other?.aliases.join("、")}
                    <small>　编号 {p.id.slice(-8)}</small>
                    {quote && (
                      <p>
                        {chapterName(catalog, quote.chapter_id)} · {quote.quote}
                      </p>
                    )}
                  </label>
                );
              })}
            </div>
          </>
        )}
        {edit.kind === "关系" && (
          <>
            <h3>{relationTitle(edit.edge, props)}</h3>
            <label>
              关系
              <input name="label" required defaultValue={edit.edge.label} />
            </label>
            <label>
              公开或私下
              <input name="visibility" defaultValue={edit.edge.visibility} />
            </label>
            <label>
              关系说明
              <textarea name="summary" defaultValue={edit.edge.summary} />
            </label>
            <label>
              动机
              <input name="motive" defaultValue={edit.edge.motive} />
            </label>
            <label>
              代价
              <input name="cost" defaultValue={edit.edge.cost} />
            </label>
          </>
        )}
        {edit.kind === "认知" && (
          <>
            <h3>{person.name}</h3>
            <label>
              命题
              <input name="title" required defaultValue={item?.title} />
            </label>
            <label>
              认知状态
              <select name="state" defaultValue={item?.state || "uncertain"}>
                {item?.state && !states[item.state] && (
                  <option value={item.state}>{item.state}</option>
                )}
                {Object.entries(states).map(([key, text]) => (
                  <option key={key} value={key}>
                    {text}
                  </option>
                ))}
              </select>
            </label>
            <label>
              获知渠道
              <input name="channel" required defaultValue={item?.channel} />
            </label>
            <label>
              故事时间
              <input
                name="story_time"
                defaultValue={item?.story_time}
                placeholder="未知可留空"
              />
            </label>
            <label>
              行文位置
              <select
                name="chapter_id"
                defaultValue={
                  item?.chapter_id ?? item?.evidence[0]?.chapter_id ?? ""
                }
              >
                <option value="">未确定</option>
                {catalog.chapters.map((c, i) => (
                  <option key={c.id} value={c.id}>
                    第{i + 1}章 · {c.title}
                  </option>
                ))}
              </select>
            </label>
            <label>
              说明
              <textarea name="summary" required defaultValue={item?.summary} />
            </label>
          </>
        )}
        <Notice>{stale ? "整理资料已更新，请关闭后重查。" : task.error}</Notice>
        <button className="primary" disabled={task.busy || stale}>
          {task.busy
            ? "正在保存…"
            : edit.kind.endsWith("人物")
              ? "确认" + edit.kind
              : "保存校正"}
        </button>
      </form>
    </Dialog>
  );
}

function StageRecord({
  stage,
  props,
  edit,
}: {
  stage: Stage;
  props: Props;
  edit: () => void;
}) {
  const { edge, start, end } = stage;
  const { view, catalog, jump } = props;
  const evidence = edge.evidence.filter(
    (e) =>
      view.through === catalog.chapters.length ||
      catalog.chapters
        .slice(0, view.through)
        .some((c) => c.id === e.chapter_id),
  );
  return (
    <li>
      <div className="spread">
        <h3>
          {start ? "第" + start + "章" : "时间未明"}　{edge.label}
        </h3>
        {!view.textOnly && (
          <button className="green" onClick={edit}>
            校正关系
          </button>
        )}
      </div>
      <small>
        {relationTitle(edge, props)} · {edge.visibility || "表里未明"}
        {end && end <= view.through ? " · 至第" + end + "章转折" : ""}
      </small>
      {!evidence.some((e) => e.quote === edge.summary) && <p>{edge.summary}</p>}
      {edge.before && <p>此前　{edge.before}</p>}
      {edge.motive && <p>动机　{edge.motive}</p>}
      {edge.cost && <p className="rust">代价　{edge.cost}</p>}
      <Quotes catalog={catalog} jump={jump} items={evidence} />
      {!evidence.length && <small>暂无可定位的原文</small>}
    </li>
  );
}

export default function RelationPanel(props: Props) {
  const { person, view, pair, update, memory, catalog } = props;
  const [edit, setEdit] = useState<Edit>();
  const cut = new Set(catalog.chapters.slice(0, view.through).map((c) => c.id));
  const visible = (k: MemoryRecord) =>
    view.through === catalog.chapters.length ||
    cut.has(k.chapter_id ?? k.evidence[0]?.chapter_id ?? "");
  const knowledge = memory.knowledge.filter(
    (k) => k.person_id === person.id && visible(k),
  );
  const analysis = person.analysis?.filter(visible) ?? [];
  const history = pair?.history ?? [];
  const chapterQuotes = (k: MemoryRecord) => (
    <>
      <Quotes
        {...props}
        items={k.evidence.filter((e) => cut.has(e.chapter_id ?? ""))}
      />
      {k.counter?.some((e) => cut.has(e.chapter_id ?? "")) && (
        <>
          <h4>反证</h4>
          <Quotes
            {...props}
            items={k.counter.filter((e) => cut.has(e.chapter_id ?? ""))}
          />
        </>
      )}
    </>
  );
  return (
    <aside className="relationPanel">
      <nav>
        {(["关系变化", "人物认知", "档案"] as const).map((section) => (
          <button
            key={section}
            className={view.section === section ? "under" : ""}
            onClick={() => update({ section })}
          >
            {section}
          </button>
        ))}
      </nav>
      {view.textOnly && <small>仅回看已写正文，不含作者校正。</small>}
      {view.section === "关系变化" &&
        (pair ? (
          <>
            <h2>
              {person.name} 与 {pair.person.name}
            </h2>
            {pair.current.map(({ edge }) => (
              <div className="tieCaption" key={edge.id}>
                <b>{relationTitle(edge, props)}</b>
                <strong>{edge.label}</strong>
                <small>{edge.visibility || "表里未明"}</small>
              </div>
            ))}
            {pair.unresolved && (
              <small>按最近写到的记录展示，故事内先后待核。</small>
            )}
            {!pair.current.length && <p>该时点没有仍生效的关系。</p>}
            <div className="wrap">
              <button onClick={() => props.center(pair.person.id)}>
                以{pair.person.name}为中心
              </button>
              {!view.compare && catalog.chapters.length > 1 && (
                <button
                  className="green"
                  onClick={() =>
                    update({
                      compare: true,
                      page: 0,
                      group: undefined,
                      from: Math.min(
                        history[0]?.start ?? 1,
                        Math.max(1, view.through - 1),
                      ),
                      through: Math.max(view.through, 2),
                    })
                  }
                >
                  对照两个时点 ↗
                </button>
              )}
            </div>
            <ol className="tieHistory">
              {history.length > 4 && (
                <li>
                  <details>
                    <summary>更早的 {history.length - 4} 处</summary>
                    <ol>
                      {history.slice(0, -4).map((stage) => (
                        <StageRecord
                          key={stage.edge.id}
                          stage={stage}
                          props={props}
                          edit={() =>
                            setEdit({ kind: "关系", edge: stage.edge })
                          }
                        />
                      ))}
                    </ol>
                  </details>
                </li>
              )}
              {history.slice(-4).map((stage) => (
                <StageRecord
                  key={stage.edge.id}
                  stage={stage}
                  props={props}
                  edit={() => setEdit({ kind: "关系", edge: stage.edge })}
                />
              ))}
            </ol>
          </>
        ) : (
          <>
            <h2>{person.name}</h2>
            <p>
              {view.compare
                ? "两个时点之间暂无已定位的关系变化。"
                : "暂无可展示的定向关系。"}
            </p>
            <button
              className="green"
              onClick={() => update({ section: "档案" })}
            >
              查看人物档案 ↗
            </button>
          </>
        ))}
      {view.section === "人物认知" && (
        <>
          <h2>{person.name}的认知</h2>
          <small>按行文位置回看。缺记录时不能推断人物不知情。</small>
          {!view.textOnly && (
            <button className="green" onClick={() => setEdit({ kind: "认知" })}>
              补充认知
            </button>
          )}
          {!knowledge.length && <p>暂无认知记录。</p>}
          {knowledge.map((k) => (
            <article key={k.id}>
              <h3>{k.title}</h3>
              <p className="rust">
                {states[k.state ?? ""] || k.state || "未确定"} ·{" "}
                {k.channel || "渠道未明"}
              </p>
              <small>
                故事时间　{k.story_time || "未知"}　
                {(k.chapter_id || k.evidence[0]?.chapter_id) &&
                  chapterName(
                    catalog,
                    k.chapter_id ?? k.evidence[0].chapter_id,
                  )}
              </small>
              <p>{k.summary}</p>
              {chapterQuotes(k)}
              {!view.textOnly && (
                <button
                  className="green"
                  onClick={() => setEdit({ kind: "认知", item: k })}
                >
                  校正认知
                </button>
              )}
            </article>
          ))}
        </>
      )}
      {view.section === "档案" && (
        <>
          <h2>{person.name}</h2>
          <p>
            {[person.faction, ...person.aliases].filter(Boolean).join(" · ")}
          </p>
          <p>{person.summary}</p>
          {!view.textOnly && (
            <div className="wrap">
              <button
                className="green"
                onClick={() => setEdit({ kind: "档案" })}
              >
                编辑档案
              </button>
              {memory.people.length > 1 && (
                <button onClick={() => setEdit({ kind: "合并人物" })}>
                  合并人物
                </button>
              )}
              {!!person.merged_from?.length && (
                <button onClick={() => setEdit({ kind: "拆回人物" })}>
                  拆回人物
                </button>
              )}
              <button
                onClick={() => props.review("character", person.name, person)}
              >
                审阅人物 ↗
              </button>
            </div>
          )}
          {analysis.map((k) => (
            <article key={k.id}>
              <h3>{k.title}</h3>
              <p>{k.summary}</p>
              {k.before && <p>此前　{k.before}</p>}
              {k.reason && <p>原因　{k.reason}</p>}
              {k.after && <p>此后　{k.after}</p>}
              {k.cost && <p>代价　{k.cost}</p>}
              {chapterQuotes(k)}
            </article>
          ))}
          <h3>回看原文</h3>
          <Quotes
            {...props}
            items={person.evidence.filter((e) => cut.has(e.chapter_id ?? ""))}
          />
        </>
      )}
      {edit && (
        <Correction
          edit={edit}
          props={props}
          close={() => setEdit(undefined)}
        />
      )}
    </aside>
  );
}
