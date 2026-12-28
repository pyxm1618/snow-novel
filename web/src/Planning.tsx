import { useState } from "react";
import { ArrowLeft } from "lucide-react";
import type { Catalog, Evidence } from "./api";
import { Outline } from "./Materials";
import { ReviewPanel } from "./ReviewPanel";
import { Source } from "./Source";
import { useMemory } from "./useMemory";

export function Planning({
  catalog,
  refresh,
  back,
}: {
  catalog: Catalog;
  refresh: () => Promise<Catalog>;
  back: () => void;
}) {
  const [review, setReview] = useState(false);
  const [source, setSource] = useState<Evidence>();
  const { summary, localError } = useMemory(
    catalog,
    undefined,
    false,
    false,
    "side",
    refresh,
  );
  return (
    <>
      <div inert={!!source}>
        <header className="bar">
          <button onClick={back}>
            <ArrowLeft />
            返回作品
          </button>
          <h2>{catalog.title}</h2>
          <button onClick={() => setReview(true)}>审稿记录</button>
        </header>
        <main className="desk">
          <div className="planPage">
            <Outline
              catalog={catalog}
              refresh={refresh}
              review={() => setReview(true)}
              jump={setSource}
            />
            {localError && <p role="alert">{localError}</p>}
          </div>
          {review && (
            <ReviewPanel
              catalog={catalog}
              refresh={refresh}
              checking={!summary}
              dirty={false}
              close={() => setReview(false)}
              jump={setSource}
            />
          )}
        </main>
      </div>
      {source && (
        <Source
          catalog={catalog}
          evidence={source}
          excerptOnly
          back={() => setSource(undefined)}
        />
      )}
    </>
  );
}
