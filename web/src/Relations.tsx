import { useEffect, useState } from "react";
import { ArrowLeft, Search, X } from "lucide-react";
import { api, bookPath, errorText } from "./api";
import { chapterPositions, localGraph, type GraphView } from "./graph";
import { memorySchema, type Memory, type RelationProps } from "./memory";
import RelationMap from "./RelationMap";
import RelationPanel from "./RelationPanel";
import { Dialog } from "./ui";
import "./relations.css";

interface Props extends RelationProps {
  view: GraphView;
  setView: (view: GraphView) => void;
  back: () => void;
}

function useReadingWindow(props: Props) {
  const { catalog, memory, view } = props;
  const through = catalog.chapters[view.through - 1]?.id;
  const key = [
    catalog.id,
    through,
    catalog.revision,
    catalog.memory_version,
  ].join("/");
  const [result, setResult] = useState<{
    key: string;
    memory?: Memory;
    error?: string;
  }>();
  const [retry, refresh] = useState(0);
  useEffect(() => {
    if (!view.textOnly || !through) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const snapshot = await api(
          bookPath(catalog.id) + "/memory?through=" + through,
          memorySchema,
          undefined,
          "GET",
          controller.signal,
        );
        if (
          snapshot.revision !== catalog.revision ||
          snapshot.memory_version !== catalog.memory_version
        )
          throw new Error("书稿或资料已更新，请重查");
        if (!controller.signal.aborted) setResult({ key, memory: snapshot });
      } catch (error) {
        if (!controller.signal.aborted)
          setResult({ key, error: errorText(error) });
      }
    }, 160);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [
    view.textOnly,
    key,
    catalog.id,
    through,
    catalog.revision,
    catalog.memory_version,
    retry,
  ]);
  const snapshot = result?.key === key ? result : undefined;
  return view.textOnly
    ? {
        ...snapshot,
        retry: () => {
          setResult(undefined);
          refresh(retry + 1);
        },
      }
    : { memory, error: undefined, retry: undefined };
}

export default function Relations(props: Props) {
  const { catalog, view, setView, chapterId, back } = props;
  const [query, search] = useState("");
  const [filter, setFilter] = useState<string>();
  const { memory, error, retry } = useReadingWindow(props);
  const count = catalog.chapters.length;
  const positions = chapterPositions(catalog);
  const update = (fields: Partial<GraphView>) =>
    setView({ ...view, ...fields });
  const center = (id: string) => {
    update({
      root: id,
      selected: undefined,
      page: 0,
      group: undefined,
      section: "关系变化",
    });
    search("");
  };
  const root = memory?.people.find((p) => p.id === view.root);
  const [narrow, setNarrow] = useState(() => window.innerWidth <= 600);
  useEffect(() => {
    const resize = () => setNarrow(window.innerWidth <= 600);
    window.addEventListener("resize", resize);
    return () => window.removeEventListener("resize", resize);
  }, []);
  const graph = memory && localGraph(memory, positions, view, narrow);
  const contacts =
    filter !== undefined && memory
      ? localGraph(memory, positions, { ...view, compare: false }, narrow)
      : undefined;
  const filtered =
    contacts?.pairs.filter(({ person, history }) =>
      [
        person.name,
        ...person.aliases,
        person.faction,
        ...history.map((s) => s.edge.label),
      ]
        .join(" ")
        .toLocaleLowerCase()
        .includes(filter!.trim().toLocaleLowerCase()),
    ) ?? [];
  const [searching, showSearch] = useState(false);
  const matches =
    memory?.people.filter((p) =>
      [p.name, p.faction, ...p.aliases]
        .join(" ")
        .toLocaleLowerCase()
        .includes(query.toLocaleLowerCase().trim()),
    ) ?? [];
  const cut = (through: number) => {
    update({
      through,
      page: 0,
      compare: through > 1 && view.compare,
      from: Math.max(1, Math.min(through - 1, view.from)),
    });
  };
  const ticks = [
    ...new Map(
      graph?.selected?.history
        .filter((s) => s.start)
        .map((s) => [s.start!, s.edge.label]),
    ).entries(),
  ].slice(-4);
  const groups = graph ? [...graph.groups.keys()] : [];
  const selectTime = (from: boolean) => (
    <select
      aria-label={from ? "起始章" : "截止章"}
      value={from ? view.from : view.through}
      onChange={(e) =>
        from
          ? update({ from: Number(e.target.value), page: 0 })
          : cut(Number(e.target.value))
      }
    >
      {catalog.chapters.map((c, i) => (
        <option
          key={c.id}
          title={c.title}
          disabled={
            from ? i + 1 >= view.through : view.compare && i + 1 <= view.from
          }
          value={i + 1}
        >
          {!view.compare && "截至"}第{i + 1}章
        </option>
      ))}
    </select>
  );
  return (
    <section
      className="net"
      role="dialog"
      aria-modal="true"
      aria-label="人物关系网"
      onKeyDown={(e) => {
        if (
          e.key === "Escape" &&
          !e.nativeEvent.isComposing &&
          !document.querySelector("dialog[open]")
        ) {
          e.stopPropagation();
          if (searching) showSearch(false);
          else back();
        }
      }}
    >
      <header className="netBar">
        <div>
          <button onClick={back}>
            <ArrowLeft />
            回到查书
          </button>
          <span>{catalog.title}</span>
        </div>
        <h2>人物关系网</h2>
        <div
          className="netFind"
          onBlur={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget)) showSearch(false);
          }}
        >
          <Search />
          <input
            type="search"
            placeholder="找人、别名或势力"
            aria-label="图中查找"
            value={query}
            onFocus={() => showSearch(true)}
            onChange={(e) => {
              showSearch(true);
              search(e.target.value);
            }}
            onKeyDown={(e) => {
              if (
                e.key === "Enter" &&
                !e.nativeEvent.isComposing &&
                matches.length === 1
              ) {
                center(matches[0].id);
                showSearch(false);
              }
            }}
          />
          <button aria-label="关闭关系网回到正文" onClick={props.close}>
            <X />
          </button>
          {searching && (
            <div className="netMatches">
              {matches.map((p) => (
                <button
                  className="entry"
                  key={p.id}
                  onClick={() => {
                    center(p.id);
                    showSearch(false);
                  }}
                >
                  <b>{p.name}　</b>
                  <small>
                    {[p.faction, ...p.aliases].filter(Boolean).join(" · ")}　
                    {p.id.slice(-6)}
                  </small>
                  <p>{p.evidence[0]?.quote}</p>
                </button>
              ))}
              {!matches.length && <small>暂无匹配人物。</small>}
            </div>
          )}
        </div>
      </header>
      <section
        className={graph?.pairs.length === 0 ? "netMain netSolo" : "netMain"}
      >
        <div className="spread netHead">
          <div>
            <button
              onClick={() => update({ section: "档案" })}
              title={root?.name}
            >
              {root?.name ?? "人物"}
            </button>
            {graph && root && !root.ambiguous && (
              <span>
                {root.aliases[0] && root.aliases[0] + "　·　"}
                {graph.pairs.length} 人　{groups.filter(Boolean).length} 个势力
              </span>
            )}
          </div>
          <nav>
            {["按势力", "只看变化"].map((label, i) => (
              <button
                key={label}
                disabled={!!i && count < 2}
                className={view.compare === !!i ? "under" : ""}
                onClick={() =>
                  update({
                    compare: !!i,
                    page: 0,
                    group: undefined,
                    through: Math.max(i + 1, view.through),
                  })
                }
              >
                {label}
              </button>
            ))}
          </nav>
        </div>
        <div className="netFilters wrap">
          {view.compare ? (
            <>
              {selectTime(true)} → {selectTime(false)}
            </>
          ) : (
            graph &&
            !!groups.length && (
              <select
                aria-label="按势力过滤"
                value={
                  view.group === undefined ? -1 : groups.indexOf(view.group)
                }
                onChange={(e) =>
                  update({ group: groups[Number(e.target.value)], page: 0 })
                }
              >
                <option value={-1}>全部势力</option>
                {groups.map((group, i) => (
                  <option value={i} key={group}>
                    {group || "未分势力"} · {graph.groups.get(group)?.length}
                  </option>
                ))}
              </select>
            )
          )}
          <select
            aria-label="资料范围"
            value={view.textOnly ? "text" : "author"}
            onChange={(e) =>
              update({
                textOnly: e.target.value === "text",
                page: 0,
                group: undefined,
              })
            }
          >
            <option value="author">作者视角 · 含全书校正</option>
            <option value="text">仅回看当时正文</option>
          </select>
          {root && (
            <button className="green" onClick={() => setFilter("")}>
              全部关系
            </button>
          )}
          {props.personId !== view.root && (
            <button onClick={() => center(props.personId)}>回到起点</button>
          )}
          {graph && graph.pages > 1 && (
            <div className="mapPages">
              <button
                disabled={!graph.page}
                onClick={() => update({ page: graph.page - 1 })}
              >
                上一组
              </button>
              {graph.page + 1} / {graph.pages}
              <button
                disabled={graph.page + 1 === graph.pages}
                onClick={() => update({ page: graph.page + 1 })}
              >
                下一组
              </button>
            </div>
          )}
        </div>
        {graph && root && !root.ambiguous ? (
          <RelationMap
            graph={graph}
            person={root}
            choose={(id) => update({ selected: id, section: "关系变化" })}
            expand={(group) => update({ group, page: 0 })}
            profile={() => update({ section: "档案" })}
          />
        ) : (
          <div className="empty">
            {error ? (
              <>
                {error}
                <button onClick={retry}>重查</button>
              </>
            ) : memory ? (
              "该时点人物身份待核，请查找其他人物或调整时点。"
            ) : (
              "正在核对该章之前的原文…"
            )}
          </div>
        )}
        <div className="mapNotes">
          {view.compare && (
            <>
              <span>新增关联</span>
              <span>转变或结束</span>
            </>
          )}
          {!!graph?.unknown && (
            <small>有 {graph.unknown} 条记录的身份或时间待核</small>
          )}
          {!!memory?.progress.gaps.length && <small>整理尚有缺口</small>}
        </div>
      </section>
      {memory && root && !root.ambiguous && graph && (
        <RelationPanel
          {...props}
          key={[root.id, graph.selected?.person.id, view.section].join("-")}
          memory={memory}
          view={view}
          person={root}
          update={update}
          pair={graph.selected}
          center={center}
        />
      )}
      {contacts && root && !root.ambiguous && (
        <Dialog
          title={root.name + "的全部关系"}
          close={() => setFilter(undefined)}
        >
          <input
            className="contactSearch"
            type="search"
            aria-label="筛选关系"
            placeholder="查姓名、别名、势力或关系"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
          <small>
            截至第{view.through}章 · {filtered.length} / {contacts.pairs.length}{" "}
            人
          </small>
          <div className="contactRows">
            {filtered.map((pair) => (
              <button
                key={pair.person.id}
                className="entry"
                onClick={() => {
                  const group = pair.person.faction;
                  const index = contacts.groups.get(group)!.indexOf(pair);
                  update({
                    compare: false,
                    group,
                    page: Math.floor(index / (narrow ? 2 : 6)),
                    selected: pair.person.id,
                    section: "关系变化",
                  });
                  setFilter(undefined);
                }}
              >
                <b>{pair.person.name}</b>　
                <small>
                  {pair.person.faction}　{pair.history.length} 条记录　
                  {pair.person.id.slice(-6)}
                </small>
                {pair.arrows.length ? (
                  pair.arrows.map((direction) => (
                    <p key={String(direction.outgoing)}>
                      {direction.outgoing
                        ? root.name + " → " + pair.person.name
                        : pair.person.name + " → " + root.name}
                      　{direction.label}
                    </p>
                  ))
                ) : (
                  <p>仅有历史记录</p>
                )}
              </button>
            ))}
            {!filtered.length && <p>暂无匹配的关系。</p>}
          </div>
        </Dialog>
      )}
      <footer className="netTime">
        {!view.compare ? (
          selectTime(false)
        ) : (
          <span>
            第{view.from} → {view.through}章
          </span>
        )}
        <div>
          <input
            aria-label="章节时间轴"
            type="range"
            min={view.compare ? view.from + 1 : 1}
            max={count}
            value={view.through}
            onChange={(e) => cut(Number(e.target.value))}
          />
          <div className="spread">
            {ticks.map(([n, label]) => (
              <button key={n} onClick={() => cut(n)}>
                {n}　{label}
              </button>
            ))}
          </div>
        </div>
        <button
          className="primary"
          onClick={() => cut(positions.get(chapterId) ?? count)}
        >
          回到当前章
        </button>
      </footer>
    </section>
  );
}
