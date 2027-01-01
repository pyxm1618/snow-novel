import { reviewMessages, ReviewGaps } from "./reviewMessages";
import { useRef, useState } from "react";
import { Bookmark, PenLine } from "lucide-react";
import { z } from "zod";
import {
  api,
  bookPath,
  chapterName,
  chapterPath,
  chapterSchema,
  localTime,
  type Catalog,
  type Evidence,
} from "./api";
import {
  authorActions,
  changes,
  kinds,
  routes,
  traceSchema,
  verdicts,
  type Review,
  type Finding,
  type Send,
} from "./review";
import "./report.css";
import { VerdictScores, SettingsSummary, Checks } from "./Versions";
import { Grant, grant, profiles } from "./ReviewForm";
import { Notice, useTask } from "./ui";

import {
  checkedExcerpt,
  FindingSources,
  Quotes,
  type SourceProps,
} from "./ReviewSources";
export { Quotes } from "./ReviewSources";

interface Props extends SourceProps {
  review: Review;
  send: Send;
  load: (id: string) => void;
  busy: boolean;
}
function Critique({
  item,
  top,
  props,
}: {
  item: Finding;
  top: boolean;
  props: Props;
}) {
  const keep = item.kind === "keep";
  const approved = item.status === "verified";
  const summary = top && props.review.front?.find((f) => f.id === item.id);
  const text = summary || item;
  const source =
    item.checked_support ||
    (summary && item.evidence.find((e) => e.quote.includes(summary.quote))) ||
    item.evidence[0];
  const quote = item.checked_support
    ? checkedExcerpt(item.checked_support)
    : summary && source?.quote.includes(summary.quote)
      ? summary.quote
      : source?.quote;

  return (
    <article
      className={"critique " + (keep ? "keep" : "revisit")}
      data-finding={item.id}
    >
      <h3>
        {keep ? <PenLine /> : <Bookmark />}
        {approved
          ? kinds[item.kind]
          : {
              pending: "待核",
              withdrawn: "已撤回",
              failed: "核查失败",
              verified: "",
            }[item.status]}{" "}
        · {item.dimension}
        <small>{routes[item.route] ?? item.route}</small>
      </h3>
      <h4>{text.judgment}</h4>
      {!approved && item.reason && <Notice>{item.reason}</Notice>}
      <p>{text.effect}</p>
      {text.condition && (
        <p>
          <span>条件</span>
          {text.condition}
        </p>
      )}
      {text.priority_reason && (
        <p>
          <span>优先</span>
          {text.priority_reason}
        </p>
      )}
      {text.cost && (
        <p className="trade">
          <span>取舍</span>
          {text.cost}
        </p>
      )}
      {source && (
        <div className="spread citation">
          <small>
            {item.checked_support && <strong>系统核验原文 · </strong>}
            {chapterName(props.catalog, source.chapter_id)} · 版{" "}
            {source.version}　{quote}
          </small>
          <button className="green" onClick={() => props.jump(source)}>
            看原文 ↗
          </button>
        </div>
      )}
      <details className="reasoning">
        <summary>依据与建议</summary>
        {approved && item.reason && <small>{item.reason}</small>}
        {summary &&
          (
            [
              "judgment",
              "effect",
              "condition",
              "priority_reason",
              "cost",
            ] as const
          ).some((k) => summary[k] !== item[k]) && (
            <div>
              <h4>{item.judgment}</h4>
              <p>{item.effect}</p>
              <p>{item.condition}</p>
              <p>{item.priority_reason}</p>
              <p>{item.cost}</p>
            </div>
          )}
        <FindingSources item={item} catalog={props.catalog} jump={props.jump} />
        {item.alternative && <p>另一种解读　{item.alternative}</p>}
        {approved && item.direction && <p>{item.direction}</p>}
        <small>
          意见号 {item.id}
          {top ? " · 主判断" : ""}
        </small>
      </details>
      <Discuss {...props} id={item.id} />
    </article>
  );
}
function Discuss({
  id,
  review,
  send,
  load,
  busy,
  catalog,
}: Props & { id: string }) {
  const [action, setAction] = useState("challenge");
  const [evidence, setEvidence] = useState<Evidence>();
  const task = useTask();
  const lookup = useRef(0);
  function invalidateEvidence() {
    lookup.current++;
    setEvidence(undefined);
    task.setError("");
  }
  async function locate(fields: FormData) {
    invalidateEvidence();
    const token = lookup.current;
    const id = String(fields.get("chapter"));
    const chapter = await api(chapterPath(catalog.id, id), chapterSchema);
    if (token !== lookup.current) return;
    if (
      chapter.id !== id ||
      chapter.version !==
        catalog.chapters.find((entry) => entry.id === id)?.version
    )
      throw new Error("原文版本已变化，请重新核查");
    const quote = String(fields.get("quote"));
    const hits: Evidence[] = [];
    if (!quote.trim()) throw new Error("请输入要核对的原句");
    for (const paragraph of chapter.paragraphs) {
      const at = paragraph.text.indexOf(quote);
      if (at === -1) continue;
      if (paragraph.text.indexOf(quote, at + 1) !== -1 || hits.length)
        throw new Error("有多个匹配处，请多写几字");
      const start = Array.from(paragraph.text.slice(0, at)).length;
      hits.push({
        chapter_id: id,
        version: chapter.version,
        paragraph_id: paragraph.id,
        start,
        end: start + Array.from(quote).length,
        quote,
      });
    }
    if (!hits.length) throw new Error("在所选章内未找到原句，请核对");
    setEvidence(hits[0]);
  }
  return (
    <details className="discuss">
      <summary>评价、质疑与追问</summary>
      <div className="wrap">
        {Object.entries(authorActions)
          .slice(0, 8)
          .map(([kind, label]) => (
            <button
              key={kind}
              disabled={busy}
              onClick={() => send("feedback", { target_id: id, kind })}
            >
              {label}
            </button>
          ))}
      </div>
      {review.feedback
        .filter(
          (f) =>
            f.target_id === id && f.report_revision === review.report_revision,
        )
        .map((f, i) => (
          <p key={i}>
            <small>
              {localTime(f.created_at)}　{authorActions[f.kind] ?? "独立复核"}
            </small>{" "}
            {f.message}
            {f.run_id && (
              <button onClick={() => load(f.run_id!)}>查看核查 ↗</button>
            )}
          </p>
        ))}
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          const fields = new FormData(e.currentTarget);
          if (
            action === "evidence" &&
            (!evidence ||
              task.busy ||
              evidence.quote !== fields.get("quote") ||
              evidence.chapter_id !== fields.get("chapter") ||
              catalog.chapters.find((c) => c.id === evidence.chapter_id)
                ?.version !== evidence.version)
          ) {
            invalidateEvidence();
            task.setError("请重新核对当前选择的反证原文");
            return;
          }
          const input = { target_id: id, ...grant(e.currentTarget) };
          if (action === "verify") send("verify", input);
          else
            send("feedback", {
              ...input,
              kind: action,
              message: fields.get("message"),
              ...(action === "evidence" && evidence
                ? { evidence: [evidence] }
                : {}),
              ...(fields.has("expand") ? { context: "book" } : {}),
            });
        }}
      >
        <select
          aria-label="讨论方式"
          value={action}
          onChange={(e) => {
            invalidateEvidence();
            setAction(e.target.value);
          }}
        >
          <option value="challenge">质疑与追问</option>
          <option value="goal">补充目标</option>
          <option value="plan">未来计划</option>
          <option value="evidence">补充正文反证</option>
          <option value="verify">独立复核</option>
        </select>
        {action === "evidence" && (
          <>
            <select
              name="chapter"
              aria-label="反证章节"
              onChange={invalidateEvidence}
            >
              {catalog.chapters.map((c) => (
                <option value={c.id} key={c.id}>
                  {chapterName(catalog, c.id)} · {c.title}
                </option>
              ))}
            </select>
            <textarea
              name="quote"
              placeholder="粘贴单段内的原句"
              required
              maxLength={1200}
              onChange={invalidateEvidence}
            />
            <button
              type="button"
              onClick={(e) => {
                const form = e.currentTarget.form!;
                void task.run(() => locate(new FormData(form)));
              }}
            >
              {task.busy
                ? "正在核对…"
                : evidence
                  ? "已定位 · 版 " + evidence.version
                  : "核对原文"}
            </button>
            <Notice>{task.error}</Notice>
          </>
        )}
        {action !== "verify" && (
          <>
            <textarea
              name="message"
              required
              maxLength={4000}
              onChange={invalidateEvidence}
              placeholder="写下不同意的地方或想追问的问题"
            />
            <label>
              <input
                type="checkbox"
                name="expand"
                onChange={invalidateEvidence}
              />
              允许扩大到全书查证
            </label>
          </>
        )}
        <Grant
          catalog={catalog}
          purpose={authorActions[action] ?? "独立复核"}
          verify={action === "verify"}
        />
        <button
          className="primary"
          disabled={busy || (action === "evidence" && !evidence)}
        >
          {action === "verify" ? "发起独立复核" : "提交追问"}
        </button>
      </form>
    </details>
  );
}
function MissingRange({ label, catalog }: { label: string; catalog: Catalog }) {
  const match = /^([^ ]+) · ([^ ]+)\[(\d+)\]—([^ ]+)\[(\d+)\]$/.exec(label);
  if (!match) return <p>未读　{label}</p>;
  const [, chapter, first, start, last, end] = match;
  const title = catalog.chapters.find((c) => c.id === chapter)?.title;
  const where =
    chapter === "大纲"
      ? "大纲"
      : [chapterName(catalog, chapter), title].filter(Boolean).join(" ");
  const span =
    first !== last
      ? "跨段区间"
      : Number(start) < Number(end)
        ? "段内第 " + (Number(start) + 1) + " 至 " + end + " 个字符"
        : "段内区间";
  return (
    <details>
      <summary>
        未读　{where} · {span}
      </summary>
      <small>原始坐标　{label}</small>
    </details>
  );
}
export function Report(props: Props) {
  const { review: r } = props;
  const [trace, setTrace] = useState<z.infer<typeof traceSchema>>();
  const task = useTask();
  const main = r.first_screen.map((id) => r.findings.find((f) => f.id === id));
  const publishable = main.filter(
    (f): f is Finding => f?.status === "verified" && f.evidence.length > 0,
  );
  const publishedIds = new Set(publishable.map((f) => f.id));
  const extra = r.findings.filter((f) => !publishedIds.has(f.id));
  const messages = reviewMessages(r);
  const v = r.verdict,
    sim = r.simulation;
  const missing = r.coverage.filter(
    (c) => c.completed !== c.total || c.missing.length,
  );
  const incomplete =
    r.verification === "incomplete" ||
    (r.kind === "verify" &&
      r.verification === undefined &&
      (["blocked", "failed", "uncertain", "partial", "cancelled"].includes(
        r.status,
      ) ||
        missing.length > 0 ||
        r.gaps.length > 0));
  const hasWithheldMain = publishable.length !== main.length;
  const withheld = new Set(
    r.findings
      .filter((f) => f.status !== "verified" || !f.evidence.length)
      .map((f) => f.id),
  );

  function assessmentValue(a: Review["assessments"][number]) {
    return a.score === null
      ? "不评分"
      : !a.finding_ids.length ||
          a.finding_ids.some(
            (id) =>
              withheld.has(id) ||
              !r.findings.some((f) => f.id === id && f.route === a.route),
          )
        ? "依据待核，暂停评分"
        : a.score + "/10";
  }
  const stopped = r.assessments.filter(
    (a) => a.score === null || assessmentValue(a) !== a.score + "/10",
  );
  const repeatedDimensions = new Set(
    stopped
      .filter(
        (a, i) => stopped.findIndex((b) => b.dimension === a.dimension) !== i,
      )
      .map((a) => a.dimension),
  );
  return (
    <div className="report">
      {missing.map((c) => (
        <Notice key={c.route}>
          {routes[c.route] ?? c.route} 仅完成 {c.completed} / {c.total}
          ，遗漏见审读范围。
        </Notice>
      ))}
      {r.status === "partial" && (
        <Notice>本次仅完成部分审读，以下结果限于已核查的内容。</Notice>
      )}
      <ReviewGaps
        messages={messages}
        compact={
          !incomplete && publishable.length > 0 && r.gaps.length > 1
            ? {
                count: r.gaps.length,
                scoreWarnings: stopped.map((a) => ({
                  id: a.id,
                  label: repeatedDimensions.has(a.dimension)
                    ? (routes[a.route] ?? a.route) + " · " + a.dimension
                    : a.dimension,
                  status:
                    a.score === null ? "暂无有效评分" : "依据待核，暂停评分",
                  reason:
                    a.score === null
                      ? (messages.reasons.get(a.id) ?? a.reason)
                      : undefined,
                })),
              }
            : undefined
        }
      />
      {incomplete && (
        <Notice>独立复核未完成，不能据此改判。请查看审读范围与遗漏。</Notice>
      )}
      {r.verification === "pending" && <Notice>尚在独立核查中。</Notice>}
      {v && !incomplete && (
        <article className="verdict">
          <h2>{verdicts[v.decision]}</h2>
          <p>{v.reason}</p>
          <VerdictScores review={r} catalog={props.catalog} />
          <Quotes {...props} items={v.evidence} />
          {v.common && <p>共识　{v.common}</p>}
          {v.difference && <p>分歧　{v.difference}</p>}
          <small>{v.independence}</small>
        </article>
      )}
      {sim && (
        <article>
          <small>
            {profiles[sim.profile] ?? "模拟读者"} · 模拟体验，非真实反馈
          </small>
          <h2>{sim.impression}</h2>
          <p>{sim.question}</p>
          <Quotes {...props} items={sim.evidence} />
          <details>
            <summary>读完再对照创作意图</summary>
            {sim.comparison}
          </details>
        </article>
      )}
      {!incomplete && (
        <>
          {hasWithheldMain && (
            <Notice>部分主判断尚无充分依据，仅展示其他已核结论。</Notice>
          )}
          {publishable.map((item) => (
            <Critique key={item.id} item={item} props={props} top />
          ))}
        </>
      )}
      {!incomplete && extra.length > 0 && (
        <details>
          <summary>校对与设定、其他编辑意见 · {extra.length}</summary>
          {extra.map((item) => (
            <Critique key={item.id} item={item} props={props} top={false} />
          ))}
        </details>
      )}
      {!incomplete && r.assessments.length > 0 && (
        <details>
          <summary>
            分项评分与依据
            <span className="scoreOverview">
              {r.assessments.map((a) => (
                <span key={a.id}>
                  {a.dimension} · {assessmentValue(a)}
                </span>
              ))}
            </span>
          </summary>
          {r.assessments.map((a) => (
            <article key={a.id}>
              <h3>
                {routes[a.route]} · {a.dimension}
              </h3>
              {a.finding_ids.map((id) => (
                <p key={id}>{r.findings.find((f) => f.id === id)?.judgment}</p>
              ))}
              <p>{messages.reasons.get(a.id) ?? a.reason}</p>
              <b>{assessmentValue(a)}</b>
              <Discuss {...props} id={a.id} />
            </article>
          ))}
        </details>
      )}
      {r.changes.map((c, i) => (
        <div key={i}>
          <h3>{changes[c.status]}</h3>
          <p>{c.reason}</p>
          <small>
            {c.previous_id} → {c.current_id}
          </small>
        </div>
      ))}
      <SettingsSummary settings={r.settings} />
      <Checks checks={r.checks} />
      <details>
        <summary>审读范围与遗漏</summary>
        {r.coverage.length === 0 && <p>尚无阅读回执。</p>}
        {r.coverage.map((c) => (
          <div key={c.route}>
            <h3>
              {routes[c.route] ?? c.route} · {c.completed}/{c.total}{" "}
              {c.route.includes("比较") ? "组" : "段区间"}
            </h3>
            {c.missing.map((s, i) => (
              <MissingRange key={i} label={s} catalog={props.catalog} />
            ))}
          </div>
        ))}
        <small>
          {r.model} · {r.usage.calls} 次调用 · 输入 {r.usage.input_tokens} ·
          输出 {r.usage.output_tokens} · 用量未知 {r.usage.unknown} 次
        </small>
        <button
          onClick={() =>
            void task.run(async () =>
              setTrace(
                await api(
                  bookPath(props.catalog.id) +
                    "/reviews/" +
                    r.run_id +
                    "/trace",
                  traceSchema,
                ),
              ),
            )
          }
        >
          核对处置记录
        </button>
        <Notice>{task.error}</Notice>
        {trace && (
          <>
            <p>
              {trace.reports && <>报告 {trace.reports.length} 版 · </>}目标{" "}
              {trace.target.length} · 封存 {trace.seals.length} · 依赖{" "}
              {trace.dependencies.length}
            </p>
            {trace.calls.map((c) => (
              <p key={c.id}>
                {c.model} · {c.stage} · {c.status} · {c.input_tokens ?? "未知"}{" "}
                / {c.output_tokens ?? "未知"}
              </p>
            ))}
            {trace.decisions.map((d) => (
              <p key={d.id}>
                {d.id} · {d.status} {d.target_id}　{d.reason}
              </p>
            ))}
          </>
        )}
      </details>
    </div>
  );
}
