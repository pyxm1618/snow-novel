import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronRight, Plus, X } from "lucide-react";
import { chapterName, type Catalog } from "./api";

export type Add = "卷" | "章";
export function Directory({
  catalog,
  current,
  go,
  add,
  close,
}: {
  catalog: Catalog;
  current?: string;
  go: (id: string) => void;
  add: (kind: Add) => void;
  close: () => void;
}) {
  const [filter, setFilter] = useState("");
  const [closed, setClosed] = useState<string[]>([]);
  const scroll = useRef<HTMLDivElement>(null);
  const [top, setTop] = useState(0);
  const [height, setHeight] = useState(720);
  const rows = useMemo(() => {
    const groups = new Map<string | null, typeof catalog.chapters>();
    groups.set(null, []);
    catalog.volumes.forEach((v) => groups.set(v.id, []));
    catalog.chapters.forEach((c) => groups.get(c.volume_id)?.push(c));
    return [...groups.entries()].flatMap(([id, entries]) => {
      const volume = catalog.volumes.find((v) => v.id === id);
      const header = volume
        ? [{ title: volume.title, id: volume.id, volume: true }]
        : [];
      const chapters = entries
        .filter(
          (e) =>
            !filter ||
            e.title.includes(filter) ||
            chapterName(catalog, e.id).includes(filter),
        )
        .map((e) => ({ ...e, volume: false }));
      if (!chapters.length && filter) return [];
      return [...header, ...(id && closed.includes(id) ? [] : chapters)];
    });
  }, [catalog, closed, filter]);
  useEffect(() => {
    const panel = scroll.current!;
    const resize = new ResizeObserver(() => setHeight(panel.clientHeight));
    resize.observe(panel);
    return () => resize.disconnect();
  }, []);
  useEffect(() => {
    if (!scroll.current) return;
    scroll.current.scrollTop = filter
      ? 0
      : Math.max(0, rows.findIndex((r) => r.id === current) * 42 - 160);
  }, [current, filter, rows.length]);
  const start = Math.max(0, Math.floor(top / 42) - 4);
  return (
    <aside className="directory stack" aria-label="章节目录">
      <div className="spread">
        <h2>
          目录 <small>{catalog.chapters.length} 章</small>
        </h2>
        <button onClick={close}>
          <X />
        </button>
      </div>
      <input
        aria-label="筛选目录"
        placeholder="章名或章号"
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
      />
      <div
        ref={scroll}
        className="dirScroll"
        onScroll={(e) => setTop(e.currentTarget.scrollTop)}
      >
        <div style={{ height: 42 * rows.length }}>
          {rows.slice(start, start + Math.ceil(height / 42) + 8).map((r, i) => (
            <button
              key={r.id}
              className={r.volume ? "vol" : current === r.id ? "active" : ""}
              style={{ top: 42 * (i + start) }}
              onClick={() =>
                r.volume
                  ? setClosed(
                      closed.includes(r.id)
                        ? closed.filter((x) => x !== r.id)
                        : [...closed, r.id],
                    )
                  : go(r.id)
              }
            >
              {r.volume ? (
                closed.includes(r.id) ? (
                  <ChevronRight />
                ) : (
                  <ChevronDown />
                )
              ) : (
                <small>{chapterName(catalog, r.id)} </small>
              )}
              {r.title}
            </button>
          ))}
        </div>
      </div>
      <div className="spread">
        <button onClick={() => add("卷")}>
          <Plus />
          新卷
        </button>
        <button onClick={() => add("章")} className="primary">
          <Plus />
          新章
        </button>
      </div>
    </aside>
  );
}
