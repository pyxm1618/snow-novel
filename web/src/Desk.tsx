import { ProfileDraft, useProfileDraft } from "./profileDraft";
import "./desk.css";
import { useEffect, useRef, useState } from "react";
import { ArrowLeft, ChevronDown, Menu, Plus } from "lucide-react";
import {
  api,
  bookPath,
  catalogSchema,
  chapterPath,
  chapterSchema,
  operation,
  saveText,
  localTime,
  volumeSchema,
  type Catalog,
  type Chapter,
} from "./api";
import { Directory, type Add } from "./Directory";
import { listDrafts, type Draft } from "./drafts";
import { ImportBook } from "./Import";
import { Dialog, Notice, useTask } from "./ui";
import { Planning } from "./Planning";
import { Workspace } from "./Workspace";

export type DeskActions = {
  owner: string;
  catalog: Catalog;
  chapter: Chapter;
  recovery?: Draft;
  refresh: () => Promise<Catalog>;
  replace: (chapter: Chapter) => void;
  leave: () => void;
  open: (id: string, ready: () => Promise<boolean>) => Promise<void>;
  add: (kind: Add) => void;
};
type DeskProps = {
  owner: string;
  initial: Catalog;
  recovery?: Draft;
  create?: string;
  leave: () => void;
};
export function Desk(props: DeskProps) {
  const state = useState(props.initial);
  return (
    <ProfileDraft catalog={state[0]}>
      <BookDesk {...props} catalogState={state} />
    </ProfileDraft>
  );
}
function BookDesk({
  owner,
  initial,
  recovery,
  create,
  leave: toShelf,
  catalogState: [catalog, setCatalog],
}: DeskProps & {
  catalogState: [Catalog, React.Dispatch<React.SetStateAction<Catalog>>];
}) {
  const plan = useProfileDraft();
  function leave() {
    if (
      (plan.dirty || plan.task.busy) &&
      !window.confirm(
        "大纲或作者资料仍有未保存的输入。确认放弃未保存内容并返回书架？",
      )
    )
      return;
    toShelf();
  }

  const [active, setActive] = useState<{
    chapter: Chapter;
    recovery?: Draft;
  }>();
  const [choice, setChoice] = useState<{ chapter: Chapter; copies: Draft[] }>();
  const [unreadable, setUnreadable] = useState<Chapter>();
  const [planning, setPlanning] = useState(create === "构思");
  const [adding, setAdding] = useState<Add>();
  const [importing, setImporting] = useState(create === "导入旧稿");
  const [directory, setDirectory] = useState(false);
  const task = useTask();
  const path = bookPath(catalog.id);
  const firstOperation = useRef(operation());
  async function refresh() {
    const result = await api(path, catalogSchema);
    setCatalog((prev) =>
      prev.revision > result.revision ||
      (prev.revision === result.revision &&
        prev.memory_version > result.memory_version)
        ? prev
        : result,
    );
    return result;
  }
  async function open(
    id: string,
    copy?: Draft,
    ready?: () => Promise<boolean>,
  ) {
    const chapter = await api(chapterPath(catalog.id, id), chapterSchema);
    if (chapter.id !== id) throw new Error("章节读取不一致");
    const drafts = await listDrafts(owner).catch(() => null);
    if (ready && !(await ready())) return;
    if (!drafts) {
      setUnreadable(chapter);
      return;
    }
    setUnreadable(undefined);
    const copies = drafts.filter(
      (d) => d.book === catalog.id && d.chapter === id,
    );
    if (
      copy &&
      !copies.some(
        (d) =>
          d.key === copy.key && d.edit.operation_id === copy.edit.operation_id,
      )
    )
      throw new Error("所选本机稿已更新，请返回书架重新选择");
    if (!copy && copies.length) {
      setChoice({ chapter, copies });
      return;
    }
    setActive({ chapter, recovery: copy });
  }
  async function addChapter(
    title: string,
    volume_id: string | null,
    operation_id = operation(),
  ) {
    const chapter = await api(path + "/chapters", chapterSchema, {
      title,
      volume_id,
      catalog_version: catalog.catalog_version,
      operation_id,
    });
    setActive({ chapter });
    setAdding(undefined);
    await refresh();
  }
  useEffect(() => {
    void task.run(async () => {
      const id = recovery?.chapter ?? initial.chapters.at(-1)?.id;
      if (id) await open(id, recovery);
      else if (create === "新书")
        await addChapter("未命名", null, firstOperation.current);
    });
  }, []);
  const addForm = adding && (
    <Dialog
      pending={task.busy}
      title={"新" + adding}
      close={() => setAdding(undefined)}
    >
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          const fields = new FormData(e.currentTarget);
          const title = String(fields.get("title")).trim();
          if (!title) return task.setError("请填写名称");
          void task.run(async () => {
            if (adding === "章")
              await addChapter(
                title,
                String(fields.get("volume") || "") || null,
              );
            else {
              await api(path + "/volumes", volumeSchema, {
                title,
                operation_id: operation(),
                catalog_version: catalog.catalog_version,
              });
              setAdding(undefined);
              await refresh();
              setDirectory(true);
            }
          });
        }}
      >
        <label>
          {adding}名<input autoFocus required maxLength={256} name="title" />
        </label>
        {adding === "章" && (
          <label>
            所属卷
            <select
              name="volume"
              defaultValue={catalog.volumes.at(-1)?.id ?? ""}
            >
              <option value="">未分卷</option>
              {catalog.volumes.map((v) => (
                <option value={v.id} key={v.id}>
                  {v.title}
                </option>
              ))}
            </select>
          </label>
        )}
        <Notice>{task.error}</Notice>
        <button className="primary" disabled={task.busy}>
          创建
        </button>
      </form>
    </Dialog>
  );
  if (!active && planning)
    return (
      <Planning
        catalog={catalog}
        refresh={refresh}
        back={() => setPlanning(false)}
      />
    );
  return (
    <>
      {!adding && task.error && (
        <div className="topError">
          <Notice>
            {task.error}
            <button onClick={() => void task.run(refresh)}>刷新目录</button>
            <button onClick={() => task.setError("")}>关闭</button>
          </Notice>
        </div>
      )}
      {active ? (
        <Workspace
          key={[
            active.chapter.id,
            active.chapter.version,
            active.recovery?.edit.operation_id,
          ].join(":")}
          owner={owner}
          catalog={catalog}
          chapter={active.chapter}
          recovery={active.recovery}
          refresh={refresh}
          replace={(chapter) => {
            setActive({ chapter });
            void task.run(refresh);
          }}
          leave={leave}
          open={(id, ready) => open(id, undefined, ready)}
          add={setAdding}
          directory={directory}
          showDirectory={setDirectory}
        />
      ) : (
        <>
          <header className="bar">
            <div className="row">
              <button onClick={() => setDirectory(!directory)}>
                <Menu />
                目录
              </button>
              <h2>
                {catalog.title} <ChevronDown />
              </h2>
            </div>
            <button onClick={leave}>
              <ArrowLeft />
              书架
            </button>
          </header>
          <main className="desk">
            {directory && (
              <Directory
                catalog={catalog}
                go={(id) => void task.run(() => open(id))}
                add={setAdding}
                close={() => setDirectory(false)}
              />
            )}
            <div className="center grow">
              <div className="stack intro">
                {task.busy ? (
                  <p>正在打开作品…</p>
                ) : importing ? (
                  <>
                    <ImportBook
                      catalog={catalog}
                      refresh={async () => {
                        const result = await refresh();
                        const last = result.chapters.at(-1);
                        if (last) {
                          setImporting(false);
                          await open(last.id);
                        } else throw new Error("导入后未找到章节");
                      }}
                    />
                    <button onClick={() => setImporting(false)}>
                      返回作品
                    </button>
                  </>
                ) : (
                  <>
                    <h1>{catalog.title}</h1>
                    <div className="row">
                      {catalog.chapters.length ? (
                        <button
                          className="primary"
                          onClick={() =>
                            void task.run(() =>
                              open(catalog.chapters.at(-1)!.id),
                            )
                          }
                        >
                          重试打开
                        </button>
                      ) : (
                        <>
                          <button
                            className="primary"
                            onClick={() => setAdding("章")}
                          >
                            <Plus />
                            新章
                          </button>
                          <button onClick={() => setAdding("卷")}>新卷</button>
                          <button onClick={() => setPlanning(true)}>
                            大纲与目标
                          </button>
                          <button onClick={() => setImporting(true)}>
                            导入旧稿
                          </button>
                        </>
                      )}
                    </div>
                  </>
                )}
              </div>
            </div>
          </main>
        </>
      )}
      {choice && (
        <Dialog
          title="本章有未同步的草稿"
          pending={task.busy}
          close={() => {
            setChoice(undefined);
            if (!active) leave();
          }}
        >
          <div className="stack">
            <p>请选择要恢复的稿件。继续编辑云端版本，也会保留这些本机副本。</p>
            {choice.copies.map((copy) => (
              <section key={copy.key} className="stack">
                <div>
                  <b>{copy.edit.body.title}</b>
                  <br />
                  <small>
                    {localTime(new Date(copy.at).toISOString())} · 基础版本{" "}
                    {copy.edit.base_version}
                  </small>
                </div>
                <blockquote>
                  {copy.edit.body.paragraphs.map((p) => p.text).join("\n")}
                </blockquote>
                <div className="spread">
                  <button onClick={() => saveText(copy.edit.body)}>
                    另存 TXT
                  </button>
                  <button
                    className="primary"
                    disabled={task.busy}
                    onClick={() =>
                      void task.run(async () => {
                        await open(choice.chapter.id, copy);
                        setChoice(undefined);
                      })
                    }
                  >
                    恢复这份草稿
                  </button>
                </div>
              </section>
            ))}
            <Notice>{task.error}</Notice>
            <button
              disabled={task.busy}
              onClick={() => {
                setActive({ chapter: choice.chapter });
                setChoice(undefined);
              }}
            >
              保留草稿，打开云端版本 {choice.chapter.version}
            </button>
          </div>
        </Dialog>
      )}
      {unreadable && (
        <Dialog
          title="无法读取本机草稿"
          pending={task.busy}
          close={() => {
            setUnreadable(undefined);
            if (!active) leave();
          }}
        >
          <div className="stack">
            <p>
              无法确认是否还有未同步的输入。请保留浏览器数据，继续打开只会读取云端稿。
            </p>
            <button onClick={() => saveText(unreadable)}>另存云端 TXT</button>
            <button
              disabled={task.busy}
              onClick={() => void task.run(() => open(unreadable.id))}
            >
              重试读取本机草稿
            </button>
            <button
              disabled={task.busy}
              onClick={() => {
                setActive({ chapter: unreadable });
                setUnreadable(undefined);
                setChoice(undefined);
              }}
            >
              打开云端版本 {unreadable.version}
            </button>
          </div>
        </Dialog>
      )}
      {addForm}
    </>
  );
}
