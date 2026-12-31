import { useEffect, useState, useRef } from "react";
import { z } from "zod";
import { api, bookPath, errorText, HttpError, type Catalog } from "./api";
import { memorySchema, versionSchema, type Memory } from "./memory";
import { loadLibrary } from "./pages";
import type { Preferences } from "./Editor";

const statusSchema = versionSchema.extend({
  etag: z.string().min(1),
  model_enabled: z.boolean(),
  progress: memorySchema.shape.progress,
});
type Status = z.infer<typeof statusSchema>;
type Snapshot = { key: string; summary: Status; local?: Memory };
export function useMemory(
  catalog: Catalog,
  chapterId: string | undefined,
  dirty: boolean,
  showLibrary: boolean,
  mode: Preferences["alerts"],
  refresh: () => Promise<Catalog>,
) {
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [book, setBook] = useState<{ key: string; memory: Memory }>();
  const [localError, setLocalError] = useState("");
  const [libraryError, setLibraryError] = useState("");
  const [loaded, setLoaded] = useState(0);
  const [retry, setRetry] = useState(0);
  const [paused, setPaused] = useState(false);
  const statusConflicts = useRef(0);
  const pageConflicts = useRef(0);
  const [stopped, setStopped] = useState(false);
  const path = bookPath(catalog.id) + "/memory";
  const key = [
    catalog.id,
    catalog.revision,
    catalog.memory_version,
    chapterId,
    retry,
  ].join(":");
  const active = !dirty && snapshot?.key === key ? snapshot : undefined;
  const latest = useRef(refresh);
  latest.current = refresh;
  const reload = () => {
    setStopped(false);
    statusConflicts.current = 0;
    pageConflicts.current = 0;
    setPaused(false);
    setRetry((n) => n + 1);
  };
  useEffect(() => {
    setSnapshot(undefined);
    if (dirty) {
      statusConflicts.current = 0;
      pageConflicts.current = 0;
      setStopped(false);
      return;
    }
    if (stopped) return;
    setLocalError("");
    const controller = new AbortController();
    const { signal } = controller;
    let etag = "",
      timer: number,
      checking = false;
    async function check() {
      if (document.hidden || signal.aborted || checking) return;
      checking = true;
      try {
        const summary = await api(
          path + "/status",
          statusSchema,
          undefined,
          "GET",
          signal,
        );
        signal.throwIfAborted();
        if (
          summary.revision !== catalog.revision ||
          summary.memory_version !== catalog.memory_version
        ) {
          setSnapshot(undefined);
          await latest.current();
          return;
        }
        if (summary.etag === etag) return;
        let local: Memory | undefined;
        if (chapterId) {
          const params = new URLSearchParams({
            chapter_id: chapterId,
            revision: String(summary.revision),
            memory_version: String(summary.memory_version),
          });
          local = await api(
            path + "?" + params,
            memorySchema,
            undefined,
            "GET",
            signal,
          );
          signal.throwIfAborted();
          if (
            local.revision !== summary.revision ||
            local.memory_version !== summary.memory_version
          )
            throw new Error("本章资料已变化，请刷新");
        }
        statusConflicts.current = 0;
        etag = summary.etag;
        setSnapshot({ key, summary, local });
        setLocalError("");
      } catch (error) {
        if (signal.aborted) return;
        etag = "";
        setSnapshot(undefined);
        setLocalError(errorText(error));
        if (error instanceof HttpError && error.status === 409) {
          if (++statusConflicts.current > 2) {
            setLocalError("稿件仍在变化。已暂停自动核查，请稍后重试。");
            setStopped(true);
            return;
          }
          try {
            await latest.current();
          } catch (e) {
            if (!signal.aborted) setLocalError(errorText(e));
          }
        }
      } finally {
        checking = false;
        if (!signal.aborted)
          timer = window.setTimeout(
            check,
            mode === "live" ? 3000 : mode === "delayed" ? 12000 : 6000,
          );
      }
    }
    const visible = () => {
      if (!document.hidden && !checking) {
        clearTimeout(timer);
        void check();
      }
    };
    timer = window.setTimeout(check, mode === "delayed" ? 3500 : 0);
    document.addEventListener("visibilitychange", visible);
    return () => {
      controller.abort();
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [key, dirty, mode, stopped]);
  const read = !!active && showLibrary && !paused;
  useEffect(() => {
    if (!showLibrary) {
      setPaused(false);
      pageConflicts.current = 0;
    }
    setLoaded(0);
    setBook(undefined);
    if (!showLibrary || (!paused && !pageConflicts.current))
      setLibraryError("");
    if (!read) return;
    const controller = new AbortController();
    const { signal } = controller;
    // 目录刷新后，等新版首个分页核对成功再放行查名，避免连续 409 时重复发出请求。
    void loadLibrary(catalog, signal, (count) => {
      if (signal.aborted) return;
      setLoaded(count);
      setLibraryError("");
    })
      .then((memory) => {
        if (!signal.aborted) {
          pageConflicts.current = 0;
          setBook({ key, memory });
        }
      })
      .catch(async (error) => {
        if (signal.aborted) return;
        if (error instanceof HttpError && error.status === 409) {
          if (++pageConflicts.current > 2) {
            setLibraryError("连续换版，已停止读取全书。请稍后重试。");
            setPaused(true);
            return;
          }
          setLibraryError("资料版次有变化，正在重新读取。");
          try {
            await new Promise((resolve) =>
              setTimeout(resolve, 500 * pageConflicts.current),
            );
            if (signal.aborted) return;
            await latest.current();
            if (!signal.aborted) setRetry((n) => n + 1);
          } catch (e) {
            if (!signal.aborted) setLocalError(errorText(e));
          }
        } else setLibraryError(errorText(error));
      });
    return () => controller.abort();
  }, [key, read, showLibrary]);
  return {
    local: active?.local,
    summary: active?.summary,
    library: read && book?.key === key ? book.memory : undefined,
    localError,
    libraryError: localError || libraryError,
    cancel: () => setPaused(true),
    paused,
    loaded,
    reload,
  };
}
