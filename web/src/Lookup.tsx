import { recordKind } from "./recordLabels";
import { Questions } from "./Questions";
import { z } from "zod";
import { cite } from "./text";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { Search, X } from "lucide-react";
import { api, bookPath, chapterName, errorText, type Evidence } from "./api";
import { recordSchema, versionSchema, type MemoryRecord } from "./memory";
import {
  Hooks,
  Outline,
  Progress,
  RecordCard,
  World,
  type MaterialsProps,
} from "./Materials";
import { Quotes } from "./Report";
import { Notice, useTask } from "./ui";
import type { Preferences } from "./Editor";

import { CreateRecord } from "./CreateRecord";
import Threads, { type ThreadView } from "./Threads";
import { startGraph, type GraphView } from "./graph";
const Relations = lazy(() => import("./Relations"));

const tabs = [
  "综合",
  "人物",
  "故事线",
  "伏笔",
  "章节",
  "世界与时间",
  "大纲与目标",
  "问这本书",
  "整理情况",
] as const;
export type Tab = (typeof tabs)[number];
interface LookupProps extends MaterialsProps {
  start: { tab: Tab; query: string; id?: string };
  error: string;
  retry: () => void;
  paused: boolean;
  cancel: () => void;
  loaded: number;
  go: (id: string) => void;
  dirty: boolean;
}

const resultsSchema = versionSchema.extend({
  results: recordSchema.array(),
  gaps: recordSchema.shape.title.array(),
});
const searchSchema = resultsSchema.extend({
  total: z.int().nonnegative(),
  next_page: z.int().positive().nullable(),
});
function matches(text: string, query: string) {
  return text.toLowerCase().includes(query.trim().toLowerCase());
}
const linked = (e: Evidence[], ids: Set<string>) =>
  !ids.size || e.some((q) => q.chapter_id && ids.has(q.chapter_id));

export function Lookup(props: LookupProps) {
  const { start, catalog, chapterId, close, go, memory, dirty } = props;
  const [tab, setTab] = useState<Tab>(start.tab);
  const [graph, setGraph] = useState<GraphView | undefined>(() =>
    start.tab === "人物" && start.id && !start.query
      ? startGraph(start.id, catalog.chapters.length)
      : undefined,
  );
  const [query, setQuery] = useState(
    start.id && ["人物", "故事线"].includes(start.tab) ? "" : start.query,
  );
  const [personId, setPerson] = useState(
    start.tab === "人物" ? start.id : undefined,
  );
  const [line, setLine] = useState<ThreadView>({
    id: start.tab === "故事线" ? start.id : undefined,
    compare: [],
  });
  const [scope, setScope] = useState("全书");
  const [from, setFrom] = useState(1);
  const [through, setThrough] = useState(catalog.chapters.length);
  const task = useTask();
  const [cutoff, setCutoff] = useState(false);
  const [pending, setPending] = useState(false);
  const [composing, setComposing] = useState(false);
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState<number>();
  const [next, setNext] = useState<number | null>(null);
  const end = cutoff && tab === "综合" ? props.selection?.end : undefined;
  const [hits, setHits] = useState<MemoryRecord[]>([]);

  const [gaps, setGaps] = useState<string[]>([]);
  const [searchError, setSearchError] = useState("");
  const path = bookPath(catalog.id) + "/memory";
  const chapters =
    scope === "本卷"
      ? catalog.chapters.filter((c) => c.volume_id === props.chapter.volume_id)
      : scope === "区间"
        ? catalog.chapters.slice(from - 1, through)
        : scope === "本章"
          ? [props.chapter]
          : catalog.chapters;
  const ids = new Set(scope === "全书" ? [] : chapters.map((c) => c.id));
  const lo = scope === "全书" ? undefined : chapters[0]?.id;
  const hi = scope === "全书" ? undefined : chapters.at(-1)?.id;
  // 换版可以中断请求，但同一次输入已等过的时间仍然有效。
  const searchAfter = useRef(0);
  useEffect(() => {
    searchAfter.current = performance.now() + 500;
  }, [path, scope, lo, hi, query, tab, dirty, page, end, composing]);
  useEffect(() => {
    setHits([]);
    setPending(false);
    setNext(null);
    setTotal(undefined);
    setGaps([]);
    setSearchError("");
    if (
      props.error ||
      !query.trim() ||
      tab !== "综合" ||
      !chapters.length ||
      composing ||
      dirty
    )
      return;
    if (Array.from(query).length > 2000) {
      setSearchError("原文检索一次最多 2000 字，请缩短检索词");
      return;
    }
    setPending(true);
    const controller = new AbortController();
    const delay = searchAfter.current
      ? Math.max(0, Math.ceil(searchAfter.current - performance.now()))
      : 500;
    const timer = setTimeout(async () => {
      searchAfter.current = 0;
      try {
        if (end && props.selection)
          cite(
            props.chapter,
            chapterId,
            props.chapter.version,
            props.selection,
          );
        const result = await api(
          path + "/search",
          searchSchema,
          {
            q: query,
            from: end ? undefined : lo,
            through: end ? chapterId : hi,
            paragraph_id: end?.paragraph_id,
            offset: end?.offset,
            page,
          },
          "POST",
          controller.signal,
        );
        if (
          result.revision !== catalog.revision ||
          result.memory_version !== catalog.memory_version
        )
          throw new Error("资料已变化，请重查");
        if (!controller.signal.aborted) {
          setTotal(result.total);
          setNext(result.next_page);
          setHits(result.results);
          setGaps(result.gaps);
        }
      } catch (e) {
        if (!controller.signal.aborted) setSearchError(errorText(e));
      } finally {
        if (!controller.signal.aborted) setPending(false);
      }
    }, delay);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [
    path,
    scope,
    lo,
    hi,
    query,
    catalog.revision,
    catalog.memory_version,
    tab,
    dirty,
    page,
    end,
    composing,
    props.error,
  ]);
  const people = (end ? [] : (memory?.people ?? [])).filter(
    (p) =>
      linked(p.evidence, ids) &&
      matches([p.name, ...p.aliases, p.faction].join(" "), query),
  );
  const person = personId ? people.find((p) => p.id === personId) : people[0];
  const wanted =
    tab === "人物"
      ? (graph?.root ?? personId)
      : tab === "故事线"
        ? line.id
        : undefined;
  const target =
    tab === "人物"
      ? memory?.people.find((p) => p.id === wanted)
      : memory?.threads.find((t) => t.id === wanted);
  const absent = !!(wanted && memory && !target && !graph?.textOnly);
  const retried = useRef("");
  useEffect(() => {
    if (!absent) return;
    const token = [catalog.revision, catalog.memory_version, tab, wanted].join(
      "/",
    );
    if (retried.current === token) return;
    retried.current = token;
    props.retry();
  }, [absent, catalog.revision, catalog.memory_version, tab, wanted]);
  const uncertain = !!(target && "ambiguous" in target && target.ambiguous);

  const entries = end
    ? []
    : chapters.filter((c) =>
        matches(chapterName(catalog, c.id) + c.title, query),
      );
  const threads = (memory?.threads ?? []).filter(
    (t) =>
      matches(t.title + t.summary, query) &&
      (!ids.size ||
        t.events.some(
          (e) => linked(e.evidence, ids) || ids.has(e.chapter_id!),
        )),
  );
  const counts: Partial<Record<Tab, number>> = {
    人物: memory ? people.length : undefined,
    故事线: memory ? threads.length : undefined,
    伏笔: memory?.hooks.length,
    章节: entries.length,
  };
  const related = tab === "人物" || tab === "综合";
  const loading = !memory && !dirty && !props.error && (
    <div className="spread indexHint">
      <span>
        {props.paused ? "已停止读取" : "正在读取全书资料"} · {props.loaded} /{" "}
        {catalog.chapters.length} 章
      </span>
      <button onClick={props.paused ? props.retry : props.cancel}>
        {props.paused ? "重新读取" : "停止读取"}
      </button>
    </div>
  );
  if (absent || (graph && uncertain && !graph.textOnly))
    return (
      <section className="library center">
        <Notice>
          {tab === "人物"
            ? "人物身份待核，无法按原记录打开关系网。"
            : "故事线归属待核，无法按原记录打开。"}
        </Notice>
        <button onClick={props.retry}>重新核对资料</button>
        <button
          onClick={() => {
            setPerson(undefined);
            setGraph(undefined);
            setLine({ compare: [] });
            setQuery("");
          }}
        >
          查看列表
        </button>
        <button aria-label="关闭查书" onClick={close}>
          回到正文
        </button>
      </section>
    );
  if (graph)
    return memory ? (
      <Suspense fallback={<p>正在打开关系网…</p>}>
        <Relations
          {...props}
          jump={(e) => props.jump(e, graph.textOnly)}
          personId={personId ?? graph.root}
          memory={memory}
          view={graph}
          setView={setGraph}
          back={() => setGraph(undefined)}
        />
      </Suspense>
    ) : (
      <section className="library center">
        <Notice>{props.error}</Notice>
        {props.error ? (
          <button onClick={() => void props.retry()}>重试</button>
        ) : (
          loading
        )}
        <button onClick={() => setGraph(undefined)}>返回查书</button>
      </section>
    );
  return (
    <section
      className="library"
      role="dialog"
      aria-modal="true"
      aria-label="查全书"
    >
      <header className="lookupBar">
        <Search />
        <input
          autoFocus
          onCompositionStart={() => setComposing(true)}
          onCompositionEnd={() => setComposing(false)}
          aria-label="查全书"
          placeholder="找人名、别名、线索、原句或章号"
          value={query}
          onChange={(e) => {
            setPage(1);
            setPerson(undefined);
            setLine({ ...line, id: undefined });
            setQuery(e.target.value);
            if (!["人物", "故事线", "伏笔", "章节"].includes(tab))
              setTab("综合");
          }}
        />
        {query && (
          <button
            onClick={() => {
              setPage(1);
              setQuery("");
            }}
          >
            清空
          </button>
        )}
        <button onClick={close}>回到{chapterName(catalog, chapterId)}</button>
        <button onClick={close} aria-label="关闭查书">
          <X />
        </button>
      </header>
      <nav className="tabs">
        {tabs.map((n) => (
          <button
            onClick={() => {
              setCutoff(false);
              setPage(1);
              setTab(n);
            }}
            key={n}
            className={tab === n ? "under" : ""}
          >
            {n} {counts[n]}
          </button>
        ))}
      </nav>
      {tabs.indexOf(tab) < 5 && (
        <div className="ranges wrap">
          {["本章", "本卷", "全书", "区间"].map((s) => (
            <button
              key={s}
              className={scope === s ? "active" : ""}
              onClick={() => {
                setPage(1);
                setCutoff(false);
                setScope(s);
                setLine({ ...line, band: undefined, column: false });
              }}
            >
              {s}
            </button>
          ))}
          {props.selection && tab === "综合" && (
            <label>
              <input
                type="checkbox"
                checked={cutoff}
                onChange={(e) => {
                  setPage(1);
                  setCutoff(e.target.checked);
                }}
              />
              只检索至选段末尾
            </label>
          )}
          {memory && (tab === "人物" || tab === "故事线") && (
            <div className="addRecords">
              {(tab === "人物"
                ? (["person", "relation"] as const)
                : (["thread", "thread_event"] as const)
              ).map((kind) => (
                <CreateRecord
                  key={kind}
                  {...props}
                  memory={memory}
                  personId={person?.id}
                  kind={kind}
                  created={() => {
                    setQuery("");
                    setScope("全书");
                  }}
                />
              ))}
            </div>
          )}
          {scope === "区间" && (
            <>
              第
              <input
                type="number"
                aria-label="首章"
                min={1}
                max={through}
                value={from}
                onChange={(e) => (
                  setPage(1),
                  setFrom(Math.min(through, Math.max(1, +e.target.value)))
                )}
              />
              至
              <input
                type="number"
                aria-label="末章"
                min={from}
                max={catalog.chapters.length}
                value={through}
                onChange={(e) => (
                  setPage(1),
                  setThrough(
                    Math.min(
                      catalog.chapters.length,
                      Math.max(from, +e.target.value),
                    ),
                  )
                )}
              />
              章
            </>
          )}
        </div>
      )}
      <div className={tab === "故事线" ? "results lineResults" : "results"}>
        {loading}
        <Notice>{task.error || searchError}</Notice>
        {dirty && <Notice>本章有未同步的改动，当前查证以云端版本为准。</Notice>}
        {props.error && tab !== "章节" && (
          <Notice>
            整理资料目前不可用 · {props.error}{" "}
            <button onClick={() => void props.retry()}>重试</button>
          </Notice>
        )}
        {related && (
          <div className="columns materials">
            <section>
              {!end && <h3>人物 {people.length || ""}</h3>}
              {people.map((p) => (
                <button
                  className={
                    "entry spread " + (person?.id === p.id ? "active" : "")
                  }
                  key={p.id}
                  onClick={() => setPerson(p.id)}
                >
                  <b>
                    {p.name}
                    {p.ambiguous ? " · 身份待核" : ""}
                  </b>
                  <small>
                    {p.aliases.join(" · ")}　{p.faction}
                  </small>
                </button>
              ))}
              {tab === "综合" && (
                <>
                  <h3>{query ? "相关原文" : "最近章节"}</h3>
                  {pending && <small>正在检索原文…</small>}
                  {total !== undefined && (
                    <div className="spread">
                      <small>
                        共 {total} 条 · 第 {page} 页
                      </small>
                      <div>
                        {page > 1 && (
                          <button onClick={() => setPage(page - 1)}>
                            上一页
                          </button>
                        )}
                        {next && (
                          <button onClick={() => setPage(next)}>下一页</button>
                        )}
                      </div>
                    </div>
                  )}
                  {hits.map((item, index) => (
                    <article className="entry" key={index}>
                      <small>
                        {recordKind(item.kind)}
                        {item.kind !== item.title && <> · {item.title}</>}
                      </small>
                      {item.summary !== item.title && <p>{item.summary}</p>}
                      <Quotes
                        {...props}
                        jump={(e) => props.jump(e, !!end)}
                        items={item.evidence}
                      />
                      {item.counter?.length ? (
                        <>
                          <h4>反证</h4>
                          <Quotes
                            {...props}
                            jump={(e) => props.jump(e, !!end)}
                            items={item.counter}
                          />
                        </>
                      ) : null}
                    </article>
                  ))}
                  {gaps.map((gap, i) => (
                    <Notice key={i}>{gap}</Notice>
                  ))}
                  {entries
                    .slice(-8)
                    .reverse()
                    .map((c) => (
                      <button
                        className="entry"
                        key={c.id}
                        onClick={() => go(c.id)}
                      >
                        {chapterName(catalog, c.id)}　{c.title}
                      </button>
                    ))}
                  {total === 0 &&
                    !hits.length &&
                    !entries.length &&
                    !people.length && <small>当前范围暂无匹配记录。</small>}
                </>
              )}
            </section>
            {person?.ambiguous ? (
              <section>
                <Notice>
                  {person.name} · 身份待核，不能将这些原文合并为一个人物。
                </Notice>
                {person.candidates?.map((c) => (
                  <button
                    className="entry"
                    key={c.id}
                    onClick={() => {
                      setQuery("");
                      setPerson(c.id);
                      setTab("人物");
                    }}
                  >
                    {c.name} ↗
                  </button>
                ))}
                <Quotes {...props} items={person.evidence} />
              </section>
            ) : person ? (
              <section>
                <div className="spread">
                  <h1>{person.name}</h1>
                  <button
                    onClick={() =>
                      void task.run(() =>
                        props.correct({
                          kind: "person",
                          id: person.id,
                          action: "follow",
                          followed: !person.followed,
                        }),
                      )
                    }
                  >
                    {person.followed ? "已关注" : "☆ 关注"}
                  </button>
                </div>
                <h4>
                  {person.faction}　{person.aliases.join("、")}
                </h4>
                <p>{person.summary}</p>
                <button
                  className="green"
                  onClick={() => props.review("character", person.name, person)}
                >
                  审阅人物 ↗
                </button>
                <div className="spread">
                  <h3>人物关系</h3>
                  <button
                    className="green"
                    onClick={() => {
                      setPerson(person.id);
                      setGraph(startGraph(person.id, catalog.chapters.length));
                    }}
                  >
                    人物关系网 ↗
                  </button>
                </div>
                {memory?.relations
                  .filter((r) => [r.source, r.target].includes(person.id))
                  .map((r) => (
                    <div key={r.id}>
                      <p>
                        {memory.people.find((p) => p.id === r.source)?.name} →{" "}
                        {memory.people.find((p) => p.id === r.target)?.name}　
                        {r.label}
                      </p>
                      <p>{r.summary}</p>
                      <Quotes {...props} items={r.evidence} />
                    </div>
                  ))}
                <h3>回看原文</h3>
                <Quotes {...props} items={person.evidence} />
                {memory?.knowledge
                  .filter((k) => k.person_id === person.id)
                  .map((k) => (
                    <RecordCard
                      {...props}
                      item={k}
                      key={k.id}
                      kind="knowledge"
                    />
                  ))}
              </section>
            ) : (
              <small>可在「整理情况」查看本书的整理进度与缺口。</small>
            )}
          </div>
        )}
        {tab === "章节" &&
          entries.map((c) => (
            <button
              className="entry spread"
              key={c.id}
              onClick={() => go(c.id)}
            >
              <b>
                {chapterName(catalog, c.id)}　{c.title}
              </b>
              <small>
                {catalog.volumes.find((v) => v.id === c.volume_id)?.title} · 版{" "}
                {c.version}
              </small>
            </button>
          ))}
        {tab === "人物" && memory && people.length === 0 && (
          <small>未找到人物或别名。</small>
        )}
        {tab === "故事线" && memory && (
          <Threads
            {...props}
            memory={memory}
            threads={threads}
            chapters={chapters}
            all={scope === "全书"}
            view={line}
            update={setLine}
          />
        )}
        {tab === "伏笔" && <Hooks {...props} ids={ids} query={query} />}
        {tab === "世界与时间" && <World {...props} />}
        {tab === "大纲与目标" && <Outline {...props} />}
        {tab === "整理情况" && <Progress {...props} />}
        {tab === "问这本书" && <Questions {...props} query={query} />}
      </div>
    </section>
  );
}
interface RelatedProps extends Pick<
  MaterialsProps,
  "memory" | "chapterId" | "jump" | "catalog"
> {
  show: (tab: Tab, query?: string, id?: string) => void;
  settings: Preferences;
  error: string;
  dirty: boolean;
}
export function Related({
  memory,
  chapterId,
  show,
  settings,
  error,
  dirty,
  jump,
  catalog,
}: RelatedProps) {
  const ids = new Set([chapterId]);
  const alerts =
    memory?.alerts.filter(
      (a) =>
        (linked(a.evidence, ids) ||
          linked(a.counter ?? [], ids) ||
          a.chapter_id === chapterId) &&
        (a.kind === "personality"
          ? settings.personality
          : settings.alerts !== "off") &&
        ["conflict", "doubt", "plan", "personality"].includes(a.kind),
    ) ?? [];
  const groups: [
    Tab,
    string,
    { title: string; id: string; summary: string }[],
  ][] = [
    [
      "人物",
      "人物关系",
      (memory?.people ?? [])
        .filter((p) => linked(p.evidence, ids))
        .map((p) => ({
          ...p,
          title: p.name,
          summary: p.ambiguous ? "身份待核" : p.summary,
        })),
    ],
    [
      "故事线",
      "故事线",
      (memory?.threads ?? []).filter((t) =>
        t.events.some(
          (e) => linked(e.evidence, ids) || e.chapter_id === chapterId,
        ),
      ),
    ],
    [
      "伏笔",
      "伏笔",
      (memory?.hooks ?? []).filter(
        (h) => linked(h.evidence, ids) || h.planned_chapter_id === chapterId,
      ),
    ],
  ];
  return (
    <>
      {alerts.length > 0 && (
        <section>
          <h3>先看这几处</h3>
          {alerts.slice(0, 3).map((item) => {
            const kind = recordKind(item.kind);
            return (
              <article key={item.id} className="signal">
                <b>
                  {kind} · {item.title}
                </b>
                {item.summary !== item.title && <p>{item.summary}</p>}
                {item.evidence.length > 0 && (
                  <>
                    <small>依据</small>
                    <Quotes
                      catalog={catalog}
                      jump={jump}
                      items={item.evidence}
                    />
                  </>
                )}
                {!!item.counter?.length && (
                  <>
                    <small>反证</small>
                    <Quotes
                      catalog={catalog}
                      jump={jump}
                      items={item.counter}
                    />
                  </>
                )}
                {!item.evidence.length && !item.counter?.length && (
                  <button onClick={() => show("整理情况")}>查看整理情况</button>
                )}
              </article>
            );
          })}
        </section>
      )}
      {!memory && (
        <small>
          {dirty
            ? "本章修改待同步，旧提示已撤下。"
            : error
              ? "资料暂不可用，仍可继续写作。"
              : "正在核对本章资料…"}
        </small>
      )}
      {groups.map(([tab, title, rows]) => (
        <section key={tab}>
          <div className="spread">
            <h3>
              {title} <small>{memory && rows.length}</small>
            </h3>
            {tab === "人物" && memory?.people.length ? (
              <button
                className="green"
                onClick={() =>
                  show(tab, "", rows[0]?.id ?? memory.people[0].id)
                }
              >
                关系网 ↗
              </button>
            ) : null}
            <button onClick={() => show(tab)}>看全部 ›</button>
          </div>
          {rows.slice(0, 3).map((r) => (
            <button
              key={r.id}
              className="digest"
              onClick={() => show(tab, r.title, r.id)}
            >
              <b>{r.title}</b>
              <small>{r.summary}</small>
            </button>
          ))}
          {memory && rows.length === 0 && <small>暂无本章记录</small>}
        </section>
      ))}
      <section className="stack">
        <button onClick={() => show("大纲与目标")}>大纲与目标 ↗</button>
        <button onClick={() => show("整理情况")}>整理情况与授权 ↗</button>
      </section>
    </>
  );
}
