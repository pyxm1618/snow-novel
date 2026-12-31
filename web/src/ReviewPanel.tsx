import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { ChevronLeft, X } from "lucide-react";
import {
  api,
  bookPath,
  chapterName,
  errorText,
  HttpError,
  localTime,
  operation,
  type Catalog,
  type Chapter,
  type Evidence,
} from "./api";
import { cite, type Selection } from "./text";
import {
  ReviewForm,
  Grant,
  grant,
  clearGrants,
  defaultTokenLimit,
} from "./ReviewForm";
import { archive, type Archive } from "./editions";
import { Versions } from "./Versions";
import { checkedExcerpt } from "./ReviewSources";
import { Report } from "./Report";
import {
  summarySchema,
  reviewSchema,
  routes,
  scopes,
  states,
  runNames,
  type Summary,
  type Review,
  type ReviewStart,
} from "./review";
import { Notice, useTask } from "./ui";
export type { ReviewStart } from "./review";
function progressLabel(run: Summary) {
  return run.status === "blocked" && run.stage !== "authorization"
    ? "已暂停"
    : states[run.status];
}
function reviewError(message: string | null) {
  return message?.replace(
    /续查点 ([a-z]+)\.(prefix|read)\.(\d+)$/,
    (original, route, phase, index) => {
      const label = routes[phase === "prefix" ? route + ".prefix" : route];
      return label
        ? "续查点　" + label + "第 " + (Number(index) + 1) + " 个区间"
        : original;
    },
  );
}
interface Props {
  catalog: Catalog;
  chapter?: Chapter;
  dirty: boolean;
  checking?: boolean;
  selection?: Selection;
  start?: ReviewStart;
  jump: (e: Evidence) => void;
  close: () => void;
  requireCloud?: () => Promise<void>;
  refresh: () => Promise<Catalog>;
}

export function ReviewPanel({
  catalog,
  chapter,
  dirty,
  checking,
  selection,
  start,
  jump,
  close,
  requireCloud,
  refresh,
}: Props) {
  const path = bookPath(catalog.id) + "/reviews";
  const [history, setHistory] = useState<Summary[]>([]);
  const [editions, setEditions] = useState<Archive>();
  const [view, setView] = useState<"form" | "history" | "result" | "versions">(
    start ? "form" : "result",
  );
  const [review, setReview] = useState<Review>();
  const [reselect, setReselect] = useState<string>();
  const seq = useRef(0);
  const [readError, setReadError] = useState("");
  const request = useRef<AbortController | null>(null);
  useEffect(
    () => () => {
      seq.current++;
      request.current?.abort();
    },
    [],
  );
  const task = useTask();
  const panel = useRef<HTMLElement>(null);
  const intent = useRef(0);
  const [tokenLimit, setTokenLimit] = useState(defaultTokenLimit);
  const invalidateApproval = useCallback(() => {
    intent.current++;
    if (panel.current) clearGrants(panel.current);
  }, []);
  useLayoutEffect(() => {
    invalidateApproval();
    return () => {
      intent.current++;
    };
  }, [
    invalidateApproval,
    catalog.id,
    catalog.catalog_version,
    catalog.profile_version,
    catalog.memory_version,
    catalog.revision,
    chapter?.version,
    dirty,
    review?.run_id,
    review?.report_revision,
    view,
    start,
    selection,
  ]);
  useLayoutEffect(() => {
    if (task.error) panel.current?.scrollTo(0, 0);
  }, [task.error]);
  const [fullWidth, setFullWidth] = useState<boolean>();
  const showPrimary =
    view === "result" && review && review.first_screen.length > 0;
  const long = review?.findings.some(
    (item) =>
      review.first_screen.includes(item.id) &&
      [
        item.judgment,
        item.effect,
        item.condition,
        item.cost,
        item.priority_reason,
        item.checked_support
          ? "系统核验原文 · " + checkedExcerpt(item.checked_support)
          : item.evidence[0]?.quote,
      ].join("").length > 210,
  );
  const [needsRoom, setNeedsRoom] = useState(false);
  useLayoutEffect(() => {
    panel.current?.scrollTo(0, 0);
    setFullWidth(undefined);
    setNeedsRoom(false);
  }, [view, review?.run_id, editions?.selected]);
  const wide = showPrimary && (fullWidth ?? (long || needsRoom));
  useLayoutEffect(() => {
    const aside = panel.current;
    if (!aside || !showPrimary || checking || fullWidth !== undefined || wide)
      return;
    const report = aside.querySelector(".report");
    if (!report) return;
    const measure = () => {
      // Keep the author's place while reading details or composing feedback.
      if (
        window.innerWidth < 986 ||
        aside.scrollTop ||
        report.querySelector("details[open]")
      )
        return;
      const cards = report.querySelectorAll(":scope > .critique");
      const last = cards[cards.length - 1];
      if (
        last &&
        last.getBoundingClientRect().bottom >
          aside.getBoundingClientRect().bottom - 12
      )
        setNeedsRoom(true);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(aside);
    observer.observe(report);
    return () => observer.disconnect();
  }, [
    wide,
    readError,
    review?.report_revision,
    review?.run_id,
    checking,
    showPrimary,
    fullWidth,
  ]);

  const running = review?.status === "running" || review?.status === "queued";
  async function read(id: string) {
    const order = ++seq.current;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    try {
      const result = await api(
        path + "/" + id,
        reviewSchema,
        undefined,
        "GET",
        controller.signal,
      );
      if (result.run_id !== id) throw new Error("审阅编号不符，请重新读取");
      if (order === seq.current) {
        setReview(result);
        setReadError("");
      }
    } catch (e) {
      if (order === seq.current && !controller.signal.aborted)
        setReadError(errorText(e));
    } finally {
      if (request.current === controller) request.current = null;
    }
  }
  function load(id: string) {
    void task.run(async () => {
      await read(id);
      setView("result");
    });
  }
  function showVersions(parent: boolean) {
    if (!review) return;
    void task.run(async () => {
      const versions = await archive(path, review, parent);
      setEditions(versions);
      setView("versions");
    });
  }
  async function list() {
    const rows = await api(path, summarySchema.array());
    setHistory(rows);
    return rows;
  }
  useEffect(() => {
    if (start) {
      task.setError("");
      setView("form");
      return;
    }
    void task.run(async () => {
      const rows = await list();
      if (!panel.current) return;
      const latest = rows.find((x) =>
        chapter ? x.chapter_id === chapter.id : x.scope === "outline",
      );
      if (latest) await read(latest.run_id);
      else setView("form");
    });
  }, [start]);
  useEffect(() => {
    if (!review || view !== "result") return;
    const timer = setInterval(
      () => {
        if (!document.hidden && !request.current && !dirty && !checking)
          void read(review.run_id);
      },
      running ? 1700 : 20000,
    );
    return () => {
      clearInterval(timer);
      seq.current++;
    };
  }, [review?.run_id, running, view, dirty, checking]);

  function send(action: string, fields: object) {
    const issued = intent.current;
    const authorized = "allow_model" in fields && fields.allow_model === true;
    void task.run(async () => {
      await requireCloud?.();
      const latest = await refresh();
      if (
        ((!action || authorized || action === "rereview") &&
          (latest.id !== catalog.id ||
            latest.revision !== catalog.revision ||
            latest.catalog_version !== catalog.catalog_version ||
            latest.profile_version !== catalog.profile_version)) ||
        (authorized &&
          (issued !== intent.current ||
            latest.memory_version !== catalog.memory_version))
      )
        throw new Error("书稿、资料或审阅条件已变化，请核查范围并重新确认。");
      if (!action && ("start" in fields || "end" in fields)) {
        const source = start?.selection ?? selection;
        if (!source || !chapter) throw new Error("请重新选择原文");
        cite(chapter, chapter.id, chapter.version, source);
      }
      const target = action ? path + "/" + review!.run_id + "/" + action : path;
      const basis =
        action && action !== "rereview"
          ? review!
          : authorized
            ? catalog
            : latest;
      const args = {
        ...(action ? { report_revision: review!.report_revision } : {}),
        ...(action === "cancel"
          ? {}
          : { revision: basis.revision, memory_version: basis.memory_version }),
      };
      const result = await api(target, reviewSchema, {
        ...fields,
        ...args,
        operation_id: operation(),
      }).catch(async (error) => {
        if (error instanceof HttpError && error.reselect) {
          if (panel.current) clearGrants(panel.current);
          if (action === "rereview" && error.message.includes("原选段或截止点"))
            setReselect(review!.run_id);
          else {
            await refresh();
            if (review) await read(review.run_id);
          }
        }
        throw error;
      });
      setReselect(undefined);
      seq.current++;
      setReview(result);
      setReadError("");
      setView("result");
    });
  }
  const outdated =
    dirty ||
    review?.status === "stale" ||
    (review &&
      (review.revision !== catalog.revision ||
        review.memory_version !== catalog.memory_version ||
        (chapter &&
          review.chapter_id === chapter.id &&
          review.version !== chapter.version)));
  return (
    <aside
      onChangeCapture={(event) => {
        intent.current++;
        const input = event.target;
        if (
          !(
            input instanceof HTMLInputElement ||
            input instanceof HTMLTextAreaElement ||
            input instanceof HTMLSelectElement
          ) ||
          !input.form ||
          input.name === "allow_model"
        )
          return;
        const grant =
          input.form.querySelector<HTMLInputElement>("[name=allow_model]");
        if (grant) grant.checked = false;
        if (input.name !== "allow_pro") clearGrants(input.form);
      }}
      ref={panel}
      className={
        "reviewPanel" +
        (showPrimary ? " hasPrimary" : "") +
        (wide ? " expandedReport" : "")
      }
    >
      <header className="spread">
        <h2>
          {view !== "result" && review && (
            <button aria-label="回到审稿" onClick={() => setView("result")}>
              <ChevronLeft />
            </button>
          )}
          {view === "versions"
            ? "历史报告"
            : view === "form"
              ? "范围与标准"
              : view === "history"
                ? "审稿记录"
                : review
                  ? runNames[review.kind]
                  : "审稿"}
        </h2>
        <div>
          {showPrimary && (
            <button onClick={() => setFullWidth(!wide)}>
              {wide ? "并排写作" : "展开报告"}
            </button>
          )}
          {view !== "form" && (
            <button onClick={() => setView("form")}>范围与标准</button>
          )}
          {view !== "history" && (
            <button
              disabled={task.busy}
              onClick={() =>
                void task.run(async () => {
                  await list();
                  setView("history");
                })
              }
            >
              记录
            </button>
          )}
          <button aria-label="关闭审稿" onClick={close}>
            <X />
          </button>
        </div>
      </header>
      {task.busy && (
        <small aria-live="polite">
          {view === "result" && !review
            ? "正在加载审稿记录…"
            : "正在处理，请稍候…"}
        </small>
      )}
      <Notice>{task.error}</Notice>
      {readError && view === "result" && (
        <Notice>
          {readError}{" "}
          <button
            onClick={() => {
              if (review) load(review.run_id);
              else setView("history");
            }}
          >
            重新核查
          </button>
        </Notice>
      )}
      {view === "form" && (
        <ReviewForm
          key={JSON.stringify([
            start?.scope,
            start?.subject,
            start?.person?.id,
            start?.selection?.start,
            start?.selection?.end,
          ])}
          catalog={catalog}
          chapter={chapter}
          start={start}
          invalidateApproval={invalidateApproval}
          refresh={refresh}
          tokenLimit={tokenLimit}
          setTokenLimit={setTokenLimit}
          send={send}
          busy={task.busy || dirty}
          selection={selection}
        />
      )}
      {view === "versions" && editions && (
        <Versions
          history={editions}
          catalog={catalog}
          jump={jump}
          load={load}
          select={(selected) => setEditions({ ...editions, selected })}
        />
      )}
      {view === "history" && (
        <div className="stack">
          {!history.length && <small>本书尚无审稿记录。</small>}
          {history.map((s) => (
            <button
              className="entry"
              disabled={task.busy}
              key={s.run_id}
              onClick={() => load(s.run_id)}
            >
              <b>
                {runNames[s.kind]} ·{" "}
                {s.chapter_id
                  ? chapterName(catalog, s.chapter_id)
                  : scopes[s.scope]}
              </b>
              <p>
                {progressLabel(s)} · {localTime(s.created_at)}
              </p>
            </button>
          ))}
        </div>
      )}
      {view === "result" && review && !readError && (
        <>
          <small>
            {scopes[review.scope]}{" "}
            {review.chapter_id && chapterName(catalog, review.chapter_id)}{" "}
            {review.version && "· 版 " + review.version} ·{" "}
            {outdated
              ? "未复核"
              : review.verification === "incomplete"
                ? "独立复核未完成"
                : progressLabel(review)}
          </small>
          {review.report_revision > 0 && (
            <button className="versionLink" onClick={() => showVersions(false)}>
              报告第 {review.report_revision} 版 · 查看历史
            </button>
          )}
          <Notice>{reviewError(review.error)}</Notice>
          {review.parent_id && (
            <button
              onClick={() =>
                (review.kind === "rereview" || review.kind === "reader") &&
                !review.parent_revision
                  ? load(review.parent_id!)
                  : showVersions(true)
              }
            >
              回到原判断 ↗
            </button>
          )}
          {checking && !outdated ? (
            <Notice>正在核对当前稿件和整理版本，暂不展示判断。</Notice>
          ) : outdated ? (
            <>
              <Notice>正文或资料已变化，旧报告不再适用。请按现稿复审。</Notice>
            </>
          ) : (
            <Report
              key={review.run_id + ":" + review.report_revision}
              review={review}
              catalog={catalog}
              jump={jump}
              send={send}
              load={load}
              busy={task.busy}
            />
          )}
          {running && !outdated && (
            <button onClick={() => send("cancel", {})}>
              取消尚未发出的调用
            </button>
          )}
          {!outdated &&
            ["blocked", "failed", "cancelled"].includes(review.status) && (
              <details>
                <summary>授权与重试</summary>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    send("resume", grant(e.currentTarget));
                  }}
                >
                  <Grant catalog={catalog} purpose="按原稿重试" />
                  <button disabled={task.busy} className="primary">
                    按原稿重试
                  </button>
                </form>
              </details>
            )}
          {reselect === review.run_id ? (
            <section className="stack">
              <p>
                请在正文重新选中要审的文字，再点「审选段」。如只指定截止处，可改选「本章」，勾选「只读到当前选段末尾」。
              </p>
              <button className="primary" onClick={close}>
                返回正文重新选择
              </button>
            </section>
          ) : (
            (outdated || review.report_revision > 0) && (
              <details>
                <summary>按现稿重新审阅</summary>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    send("rereview", {
                      ...grant(e.currentTarget),
                      ...(chapter && review.chapter_id === chapter.id
                        ? { version: chapter.version }
                        : {}),
                    });
                  }}
                >
                  <Grant catalog={catalog} purpose="按现稿重新审阅" />
                  <button disabled={task.busy || dirty} className="primary">
                    发起复审
                  </button>
                </form>
              </details>
            )
          )}
        </>
      )}
    </aside>
  );
}
