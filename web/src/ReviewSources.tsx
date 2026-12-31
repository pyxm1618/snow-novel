import { chapterName, type Catalog, type Evidence } from "./api";
import type { Finding } from "./review";

// Match the report’s 42-code-point front limit without changing jump coordinates.
export function checkedExcerpt(source: Evidence) {
  const points = Array.from(source.quote);
  return points.length > 42 ? points.slice(0, 42).join("") + "…" : source.quote;
}

export interface SourceProps {
  catalog: Catalog;
  jump: (e: Evidence) => void;
}
export function Quotes({
  catalog,
  jump,
  items,
}: { items: Evidence[] } & SourceProps) {
  return (
    <>
      {items.map((e, i) => (
        <button key={i} className="quote" onClick={() => jump(e)}>
          <small>
            {chapterName(catalog, e.chapter_id)} · 版 {e.version} ↗
          </small>
          <span>{e.quote}</span>
        </button>
      ))}
    </>
  );
}

export function FindingSources({
  item,
  ...props
}: SourceProps & { item: Finding }) {
  return (
    <>
      {item.checked_support && (
        <>
          <h4>系统核验原文</h4>
          <Quotes {...props} items={[item.checked_support]} />
          <h4>模型原引</h4>
        </>
      )}
      <Quotes {...props} items={item.evidence} />
      {item.counter.length > 0 && (
        <>
          <h4>反证</h4>
          <Quotes {...props} items={item.counter} />
        </>
      )}
    </>
  );
}
