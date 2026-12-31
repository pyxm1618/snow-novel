import { useEffect, useRef, useState } from "react";
import { z } from "zod";
import { ArrowLeft } from "lucide-react";
import {
  api,
  bookPath,
  profileSchema,
  chapterName,
  chapterPath,
  chapterSchema,
  type Catalog,
  type Chapter,
  type Evidence,
} from "./api";
import { quoteRange } from "./text";
import { Notice, useTask } from "./ui";

export function Source({
  catalog,
  current,
  evidence,
  excerptOnly = false,
  back,
}: {
  catalog: Catalog;
  current?: string;
  evidence: Evidence;
  excerptOnly?: boolean;
  back: () => void;
}) {
  const task = useTask();
  const [restricted, setRestricted] = useState(
    excerptOnly && !!evidence.chapter_id,
  );
  const [source, setSource] = useState<Chapter>();
  const [outline, setOutline] = useState<{
    text: string;
    start: number;
    end: number;
  }>();
  const mark = useRef<HTMLElement>(null);
  useEffect(() => {
    if (restricted) return;
    if (!evidence.chapter_id) {
      void task.run(async () => {
        let text: string | undefined = catalog.profile.outline;
        if (catalog.profile_version !== evidence.version) {
          const history = await api(
            bookPath(catalog.id) + "/profiles",
            z.array(z.object({ version: z.int(), profile: profileSchema })),
          );
          text = history.find((entry) => entry.version === evidence.version)
            ?.profile.outline;
        }
        if (!text) throw new Error("未找到对应的大纲版本，请重查");
        setOutline({ text, ...quoteRange({ id: "outline", text }, evidence) });
      });
      return;
    }
    const chapterId = evidence.chapter_id;
    void task.run(async () => {
      const chapter = await api(
        chapterPath(catalog.id, chapterId) + "?version=" + evidence.version,
        chapterSchema,
      );
      const p = chapter.paragraphs.find((p) => p.id === evidence.paragraph_id);
      if (
        !p ||
        chapter.version !== evidence.version ||
        chapter.id !== chapterId
      )
        throw new Error("原段或章版本已失效，请重新查证");
      quoteRange(p, evidence);
      setSource(chapter);
    });
  }, [evidence, restricted]);
  useEffect(() => {
    void mark.current?.scrollIntoView({ block: "center" });
  }, [source, outline]);
  return (
    <div className="source">
      <header className="bar">
        <button className="green" onClick={back}>
          <ArrowLeft />
          {current
            ? "回到" + chapterName(catalog, current) + "落笔处"
            : "回到大纲"}
        </button>
        <span>
          只读引文 · {chapterName(catalog, evidence.chapter_id)} · 版本{" "}
          {evidence.version}
        </span>
      </header>
      <div className="paperScroll">
        <article className="prose">
          <Notice>{task.error}</Notice>
          {restricted && (
            <>
              <h2>限定视角 · 仅显示本次引文</h2>
              {catalog.chapters.find((c) => c.id === evidence.chapter_id)
                ?.version !== evidence.version && (
                <Notice>这条引文来自历史版本。</Notice>
              )}
              <p>
                <mark ref={mark}>{evidence.quote}</mark>
              </p>
              <button className="green" onClick={() => setRestricted(false)}>
                切换到作者视角，查看该版全章（含后文）
              </button>
            </>
          )}
          {!evidence.chapter_id && (
            <>
              <h2>大纲引文</h2>
              {catalog.profile_version !== evidence.version && (
                <Notice>这是历史大纲。</Notice>
              )}
              {outline && (
                <p>
                  {outline.text.slice(0, outline.start)}
                  <mark ref={mark}>
                    {outline.text.slice(outline.start, outline.end)}
                  </mark>
                  {outline.text.slice(outline.end)}
                </p>
              )}
            </>
          )}
          {source && (
            <>
              <h1>{source.title}</h1>
              {catalog.chapters.find((c) => c.id === source.id)?.version !==
                source.version && (
                <Notice>这条依据来自历史版本，不能当作现稿。</Notice>
              )}
              {source.paragraphs.map((p) => {
                if (p.id !== evidence.paragraph_id)
                  return <p key={p.id}>{p.text || "\u00a0"}</p>;
                const { start, end } = quoteRange(p, evidence);
                return (
                  <p key={p.id}>
                    {p.text.slice(0, start)}
                    <mark ref={mark}>{p.text.slice(start, end)}</mark>
                    {p.text.slice(end)}
                  </p>
                );
              })}
            </>
          )}
        </article>
      </div>
    </div>
  );
}
