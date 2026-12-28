import { useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  ChevronDown,
  ChevronsRight,
  Maximize,
  Menu,
  Minimize,
  PanelRightOpen,
  Search,
} from "lucide-react";
import {
  api,
  bookPath,
  chapterName,
  download,
  errorText,
  HttpError,
  operation,
  okSchema,
  type Evidence,
} from "./api";
import type { DeskActions } from "./Desk";
import { Directory } from "./Directory";
import { forgetDraft, SyncSession } from "./drafts";
import {
  Manuscript,
  defaults,
  type Writer,
  type Cursor,
  type SelectionAction,
  type Preferences,
} from "./Editor";
import { Compare, History } from "./History";
import { ImportBook } from "./Import";
import { Reorder, Settings } from "./Settings";
import { Source } from "./Source";
import { Dialog, Notice, useTask } from "./ui";
import { cite, type Selection } from "./text";
import { ConflictDraft, type Unapplied } from "./ConflictDraft";
import { useMemory } from "./useMemory";
import { Lookup, Related, type Tab } from "./Lookup";
import { ReviewPanel, type ReviewStart } from "./ReviewPanel";

type Modal =
  "history" | "conflict" | "settings" | "reorder" | "export" | "hook";
type Sidebar = "related" | "review" | "hidden";
interface Props extends DeskActions {
  directory: boolean;
  showDirectory: (open: boolean) => void;
}
export function Workspace({
  owner,
  catalog,
  chapter,
  recovery,
  refresh,
  replace,
  open,
  add,
  leave,
  directory,
  showDirectory,
}: Props) {
  const writer = useRef<Writer | null>(null);
  const task = useTask();
  const [menu, setMenu] = useState(false);
  const [find, setFind] = useState(false);
  const [modal, setModal] = useState<Modal>();
  const [sidebar, setSidebar] = useState<Sidebar>(() =>
    window.innerWidth < 741 ? "hidden" : "related",
  );
  const [focus, setFocus] = useState(false);
  const preferenceKey = "snow.prefs." + owner;
  const [settings, setSettings] = useState<Preferences>(() => {
    try {
      const raw = localStorage.getItem(preferenceKey);
      if (!raw) return defaults;
      const pref = JSON.parse(raw);
      if (
        pref.fontSize >= 16 &&
        pref.fontSize <= 30 &&
        pref.spacing >= 1.5 &&
        pref.spacing <= 3 &&
        ["side", "live", "delayed", "off"].includes(pref.alerts) &&
        typeof pref.personality === "boolean"
      )
        return pref;
    } catch {
      return defaults;
    }
    return defaults;
  });
  function updateSettings(next: Preferences) {
    setSettings(next);
    try {
      localStorage.setItem(preferenceKey, JSON.stringify(next));
    } catch {
      task.setError("偏好仅本章生效，本机存储不可用");
    }
  }
  const [lookup, setLookup] = useState<{
    tab: Tab;
    query: string;
    id?: string;
  }>();
  const [review, setReview] = useState<ReviewStart>();
  const [source, setSource] = useState<{
    evidence: Evidence;
    cursor: Cursor;
    excerptOnly: boolean;
  }>();
  const [selected, setSelected] = useState<Selection>();
  const path = bookPath(catalog.id);
  const [session] = useState(
    () =>
      new SyncSession(
        owner,
        catalog.id,
        chapter,
        (s) => setStatus(s),
        (_saved, acknowledged) => {
          void refresh().catch((e) => task.setError(errorText(e)));
          if (recovery && recovery.edit.operation_id === acknowledged)
            void forgetDraft(recovery).catch(() =>
              task.setError("原草稿未能清除，请在书架复查"),
            );
        },
      ),
  );
  const [status, setStatus] = useState(session.state);
  const currentChapter = {
    ...session.cloud,
    volume_id:
      catalog.chapters.find((c) => c.id === chapter.id)?.volume_id ?? null,
  };
  const staleChapter =
    catalog.chapters.find((c) => c.id === chapter.id)?.version !==
    status.version;
  const memory = useMemory(
    catalog,
    chapter.id,
    status.dirty || staleChapter,
    !!lookup,
    settings.alerts,
    refresh,
  );
  const activeMemory = memory.local;
  const memoryError = staleChapter
    ? "章版与云端不同，重新打开本章可查看新稿"
    : memory.localError;
  useEffect(() => {
    if (recovery) session.recover(recovery);
    const online = () => void session.flush();
    const unload = (e: BeforeUnloadEvent) => {
      if (session.state.dirty) {
        e.preventDefault();
        e.returnValue = true;
      }
    };
    window.addEventListener("online", online);
    window.addEventListener("beforeunload", unload);
    return () => {
      session.close();
      window.removeEventListener("online", online);
      window.removeEventListener("beforeunload", unload);
    };
  }, [session, recovery]);
  async function requireCloud() {
    if (writer.current?.editor.view.composing) throw new Error("请先完成输入");
    if (!(await session.flush()))
      throw new Error("请先同步当前正文或处理版本冲突");
  }
  const [conflictDraft, setConflictDraft] = useState<Unapplied>();
  const [showConflict, setShowConflict] = useState(false);
  async function correct(changes: object, consent = false) {
    await requireCloud();
    if (!activeMemory) throw new Error("资料正在更新，请稍后再试");

    try {
      await api(
        path + "/memory/" + (consent ? "consent" : "correct"),
        okSchema,
        {
          ...changes,
          operation_id: operation(),
          revision: activeMemory.revision,
          base_version: activeMemory.memory_version,
        },
      );
    } catch (error) {
      if (error instanceof HttpError && error.status === 409) {
        setConflictDraft({
          changes,
          reason: error.message,
          revision: activeMemory.revision,
          version: activeMemory.memory_version,
        });
        setShowConflict(true);
        memory.reload();
      }
      throw error;
    }
    setConflictDraft(undefined);
    await refresh();
    memory.reload();
  }
  const resumeAfterClose = useRef<Cursor | null>(null);
  useLayoutEffect(() => {
    if (!source && !lookup && resumeAfterClose.current) {
      writer.current?.resume(resumeAfterClose.current);
      resumeAfterClose.current = null;
    }
  }, [source, lookup]);
  function closeLookup() {
    setLookup(undefined);
  }
  function showLookup(tab: Tab = "综合", query = "", id?: string) {
    setMenu(false);
    if (writer.current && !writer.current.editor.view.composing) {
      try {
        resumeAfterClose.current = writer.current.cursor();
      } catch (e) {
        task.setError(errorText(e));
      }
    }
    navigation.current++;
    setLookup({ tab, query, id });
  }
  function reviewScope(
    scope: ReviewStart["scope"],
    subject?: string,
    person?: import("./memory").Person,
    selection?: Selection,
  ) {
    resumeAfterClose.current = null;
    setLookup(undefined);
    setFocus(false);
    setReview({
      scope,
      subject,
      selection,
      person:
        person && !person.ambiguous
          ? {
              id: person.id,
              name: person.name,
              kind: "memory",
              label: person.faction || "人物档案",
            }
          : undefined,
    });
    setSidebar("review");
  }
  function choose(intent: SelectionAction, selection: Selection) {
    setSelected(selection);
    setFind(false);
    if (intent === "search") showLookup("综合", selection.text);
    if (intent === "review")
      reviewScope("selection", undefined, undefined, selection);
    if (intent === "hook") setModal("hook");
  }
  function jump(evidence: Evidence, excerptOnly = false) {
    if (!writer.current || writer.current.editor.view.composing) return;
    try {
      setSource({ evidence, excerptOnly, cursor: writer.current.cursor() });
    } catch (e) {
      task.setError(errorText(e));
    }
  }
  function back() {
    if (source) resumeAfterClose.current = source.cursor;
    setLookup(undefined);
    setSource(undefined);
  }
  const navigation = useRef(0);
  function go(id: string) {
    if (id === chapter.id) {
      setLookup(undefined);
      return;
    }
    void task.run(async () => {
      const ticket = ++navigation.current;
      if (!(await session.canLeave()) || ticket !== navigation.current) return;
      const generation = session.generation;
      await open(id, async () => {
        if (!session.live || ticket !== navigation.current) return false;
        if (document.querySelector("dialog[open]")) return false;
        if (generation === session.generation) return true;
        if (session.state.dirty && !session.state.local)
          throw new Error("切章期间有新输入，请先保存或另存，再切换章节");
        return (await session.canLeave()) && ticket === navigation.current;
      });
    });
  }
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (e.isComposing || modal || document.querySelector("dialog[open]"))
        return;
      if (e.key === "Escape") {
        navigation.current++;
        if (source) back();
        else if (lookup) setLookup(undefined);
        else if (menu) setMenu(false);
        else if (find) setFind(false);
        else if (focus) setFocus(false);
        return;
      }
      if (!(e.metaKey || e.ctrlKey) || source || lookup) return;
      if (e.key.toLowerCase() === "k") {
        e.preventDefault();
        showLookup();
      }
      if (e.key.toLowerCase() === "f") {
        e.preventDefault();
        setFind(true);
      }
      if (e.key.toLowerCase() === "s") {
        e.preventDefault();
        void session.flush();
      }
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  });
  function close() {
    setModal(undefined);
  }
  function create(kind: "卷" | "章") {
    void task.run(async () => {
      await requireCloud();
      add(kind);
    });
  }
  function toggleFocus() {
    setFocus(!focus);
    setMenu(false);
  }
  const memoryProps = {
    catalog,
    chapterId: chapter.id,
    memory: activeMemory,
    jump,
    correct,
    review: reviewScope,
    close: closeLookup,
  };
  return (
    <>
      <div inert={!!source || !!lookup}>
        <header className="bar">
          <div className="row">
            <button
              onClick={() => {
                setFocus(false);
                showDirectory(!directory);
              }}
            >
              <Menu />
              目录
            </button>
            <button className="workName" onClick={() => setMenu(!menu)}>
              {catalog.title}
              <ChevronDown />
            </button>
          </div>
          <div className="row">
            <button onClick={() => showLookup()}>
              <Search />
              查全书 <kbd>⌘ K</kbd>
            </button>
            <button
              className={sidebar === "review" && !focus ? "under" : ""}
              onClick={() => {
                setFocus(false);
                setReview(undefined);
                setSidebar(
                  sidebar === "review" && !focus ? "related" : "review",
                );
              }}
            >
              审稿
            </button>
            <button onClick={toggleFocus}>
              {focus ? (
                <>
                  <Minimize />
                  退出专注
                </>
              ) : (
                <>
                  <Maximize />
                  专注
                </>
              )}
            </button>
            {sidebar === "hidden" && !focus && (
              <button
                aria-label="展开本章相关"
                onClick={() => setSidebar("related")}
              >
                <PanelRightOpen />
              </button>
            )}
          </div>
        </header>
        {menu && (
          <>
            <div className="dismiss" onClick={() => setMenu(false)} />
            <nav className="workMenu" onClick={() => setMenu(false)}>
              <button
                onClick={() =>
                  void task.run(async () => {
                    if (await session.canLeave()) leave();
                  })
                }
              >
                返回书架
              </button>
              <button onClick={() => create("章")}>新章</button>
              <button onClick={() => create("卷")}>新卷</button>
              <button onClick={() => setModal("reorder")}>调整章节顺序</button>
              <button onClick={() => setFind(true)}>查找本章</button>
              <button onClick={() => setModal("settings")}>排版与提醒</button>
              <button onClick={() => showLookup("大纲与目标")}>
                大纲与目标
              </button>
              <button onClick={() => showLookup("整理情况")}>
                整理情况与授权
              </button>
              <button onClick={() => setModal("history")}>历史版本</button>
              <button onClick={() => setModal("export")}>保存与导出</button>
            </nav>
          </>
        )}
        <main
          className={
            "desk " + (sidebar === "review" && !focus ? "reviewing" : "")
          }
        >
          {directory && !focus && (
            <Directory
              catalog={catalog}
              current={chapter.id}
              go={go}
              add={create}
              close={() => showDirectory(false)}
            />
          )}
          <Manuscript
            catalog={catalog}
            session={session}
            state={status}
            writer={writer}
            settings={settings}
            seed={recovery?.edit.body ?? chapter}
            onSelect={choose}
            openConflict={() => setModal("conflict")}
            find={find}
            quitFind={() => setFind(false)}
          />
          {!focus && sidebar === "related" && (
            <aside className="related">
              <div className="spread">
                <h2>本章相关</h2>
                <button
                  aria-label="收起本章相关"
                  onClick={() => setSidebar("hidden")}
                >
                  <ChevronsRight />
                </button>
              </div>
              {memory.summary && (
                <p className="indexHint">
                  已整理 {memory.summary.progress.done} /{" "}
                  {memory.summary.progress.total} 章 ·{" "}
                  {memory.summary.progress.model_done} 章已深读
                </p>
              )}
              {memory.localError && (
                <button className="green" onClick={memory.reload}>
                  重新核查本章
                </button>
              )}
              <Related
                {...memoryProps}
                settings={settings}
                show={showLookup}
                error={memoryError}
                dirty={status.dirty}
              />
            </aside>
          )}
          {!focus && sidebar === "review" && (
            <ReviewPanel
              catalog={catalog}
              chapter={currentChapter}
              dirty={status.dirty}
              checking={!memory.summary || staleChapter}
              selection={selected}
              start={review}
              jump={(e) => jump(e, true)}
              close={() => setSidebar("related")}
              requireCloud={requireCloud}
              refresh={refresh}
            />
          )}
        </main>
      </div>
      {task.error && !modal && (
        <div className="topError">
          <Notice>
            {task.error}
            <button onClick={() => task.setError("")}>关闭</button>
          </Notice>
        </div>
      )}
      {modal === "settings" && writer.current && (
        <Settings
          writer={writer.current}
          value={settings}
          change={updateSettings}
          close={close}
        />
      )}
      {modal === "history" && (
        <History session={session} close={close} replace={replace} />
      )}
      {modal === "conflict" && writer.current && status.conflict && (
        <Compare
          session={session}
          local={writer.current.body()}
          close={close}
          replace={replace}
        />
      )}
      {modal === "reorder" && (
        <Reorder
          catalog={catalog}
          current={chapter.id}
          refresh={refresh}
          close={close}
        />
      )}
      {modal === "export" && (
        <Dialog title="保存与导出" close={close}>
          <div className="stack">
            <p>
              {chapterName(catalog, chapter.id)} ·{" "}
              {status.dirty ? "等待同步" : "云端版本 " + status.version}
            </p>
            {(["txt", "zip"] as const).map((format) => (
              <button
                className="primary"
                disabled={task.busy}
                key={format}
                onClick={() =>
                  void task.run(async () => {
                    await requireCloud();
                    await download(
                      path + "/export?format=" + format,
                      catalog.title + "." + format,
                    );
                  })
                }
              >
                {format === "txt" ? "导出全书 TXT" : "导出正文和计划 ZIP"}
              </button>
            ))}
            <Notice>{task.error}</Notice>
            <ImportBook
              catalog={catalog}
              refresh={async () => {
                await refresh();
              }}
            />
          </div>
        </Dialog>
      )}
      {modal === "hook" && selected && (
        <Dialog title="标记伏笔" close={close}>
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault();
              const title = String(new FormData(e.currentTarget).get("title"));
              void task.run(async () => {
                const evidence = cite(
                  writer.current!.body(),
                  chapter.id,
                  session.cloud.version,
                  selected,
                );
                await correct({
                  kind: "hook",
                  action: "create",
                  title,
                  summary: selected.text,
                  evidence,
                });
                close();
                showLookup("伏笔");
              });
            }}
          >
            <label>
              名称
              <input
                name="title"
                required
                maxLength={128}
                defaultValue={Array.from(selected.text).slice(0, 20).join("")}
              />
            </label>
            <blockquote>{selected.text}</blockquote>
            <Notice>{task.error}</Notice>
            <Notice>{memoryError}</Notice>
            <button className="primary" disabled={!activeMemory || task.busy}>
              {activeMemory ? "保存" : "等待稿件与资料同步"}
            </button>
          </form>
        </Dialog>
      )}
      {lookup && (
        <div className="veil" inert={!!source}>
          <Lookup
            {...memoryProps}
            start={lookup}
            go={go}
            refresh={refresh}
            memory={memory.library}
            error={memoryError || memory.libraryError}
            retry={memory.reload}
            paused={memory.paused}
            cancel={memory.cancel}
            loaded={memory.loaded}
            dirty={status.dirty}
            selection={selected}
            chapter={currentChapter}
          />
        </div>
      )}
      {conflictDraft && showConflict && (
        <ConflictDraft
          draft={conflictDraft}
          close={() => setShowConflict(false)}
          check={async () => {
            await refresh();
            memory.reload();
          }}
        />
      )}
      {conflictDraft && !showConflict && !source && (
        <button
          className="recoverCorrection"
          onClick={() => setShowConflict(true)}
        >
          查看未保存输入
        </button>
      )}
      {source && (
        <Source
          catalog={catalog}
          current={chapter.id}
          evidence={source.evidence}
          excerptOnly={source.excerptOnly}
          back={back}
        />
      )}
    </>
  );
}
