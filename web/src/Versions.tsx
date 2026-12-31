import { reviewMessages, ReviewGaps, ScoreReason } from "./reviewMessages";
import { useEffect, useState } from "react";
import {
  bookPath,
  chapterName,
  errorText,
  localTime,
  type Catalog,
  type Evidence,
} from "./api";
import { compareScores, archive, type Archive } from "./editions";
import {
  authorActions,
  routes,
  verdicts,
  kinds,
  type Review,
  type ScoreChange,
} from "./review";
import { Notice } from "./ui";
import { profiles } from "./ReviewForm";
import { FrozenRules } from "./StandardDetails";

export function ScoreChanges({ items }: { items: ScoreChange[] }) {
  return (
    <div className="scoreChanges">
      {items.map((item) => (
        <div key={item.id}>
          <div className="spread">
            <b>{item.dimension}</b>
            <strong>
              {item.previous_score === null
                ? "未评分"
                : item.previous_score + "/10"}{" "}
              → {item.new_score === null ? "未评分" : item.new_score + "/10"}
            </strong>
          </div>
          <small>
            {routes[item.route] ?? item.route} ·{" "}
            {item.affected ? "本次涉及" : "未涉及"} ·{" "}
            {item.new_score === item.previous_score ? "分数未变" : "分数调整"}
          </small>
          {item.previous_reason !== item.new_reason && (
            <div>
              原依据　
              <ScoreReason
                route={item.route}
                score={item.previous_score}
                reason={item.previous_reason}
              />
            </div>
          )}
          <div>
            {item.previous_reason === item.new_reason ? "依据　" : "本次依据　"}
            <ScoreReason
              route={item.route}
              score={item.new_score}
              reason={item.new_reason}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

export function VerdictScores({
  review,
  catalog,
}: {
  review: Review;
  catalog: Catalog;
}) {
  const v = review.verdict;
  const [legacy, setLegacy] = useState<{ items: ScoreChange[]; key: string }>();
  const [error, setError] = useState("");
  const key = review.run_id + ":" + review.report_revision;
  useEffect(() => {
    if (!v || v.score_changes?.length) return;
    const controller = new AbortController();
    setError("");
    const fromParent =
      !!review.parent_id && ["verify", "challenge"].includes(review.kind);
    if (!fromParent && review.report_revision < 2) return;
    void archive(
      bookPath(catalog.id) + "/reviews",
      review,
      fromParent,
      controller.signal,
    )
      .then((history) => {
        if (controller.signal.aborted) return;
        const before =
          history.editions[history.selected - (fromParent ? 1 : 2)];
        if (!before) throw new Error("缺少改判前报告");
        setLegacy({ key, items: compareScores(before, review) });
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(errorText(e));
      });
    return () => controller.abort();
  }, [key, catalog.id]);
  if (!v) return null;
  const items = v.score_changes?.length
    ? v.score_changes
    : legacy?.key === key
      ? legacy.items
      : undefined;
  return (
    <>
      <Notice>{error}</Notice>
      {items?.length ? (
        <ScoreChanges items={items} />
      ) : (
        v.previous_score !== null && (
          <b>
            {v.previous_score}/10 →{" "}
            {v.new_score === null ? "未评分" : v.new_score + "/10"}
          </b>
        )
      )}
    </>
  );
}

const sourceNames = {
  book: "沿用书级",
  character: "人物与全书",
  override: "本次覆盖",
  feedback: "讨论后更新",
  cleared: "本次清空",
};
export function SettingsSummary({
  settings,
}: {
  settings: Review["settings"];
}) {
  if (!settings) return null;
  return (
    <details>
      <summary>本次目标与标准 · 版本 {settings.version}</summary>
      <small>书级资料版本 {settings.profile_version}</small>
      <h3>目标 · {sourceNames[settings.goal_source]}</h3>
      <p>{settings.goal || "未指定"}</p>
      {settings.intent && settings.intent.original !== settings.goal && (
        <p>
          原话 ·{" "}
          {sourceNames[settings.intent.source as keyof typeof sourceNames]} ·
          资料版 {settings.intent.profile_version}　
          {settings.intent.original || "未指定"}
        </p>
      )}
      <FrozenRules
        rules={settings.standards}
        changes={settings.changes}
        intent={settings.intent}
      />
      <h3>标准 · {sourceNames[settings.criteria_source]}</h3>
      {settings.criteria.length ? (
        settings.criteria.map((c, i) => <p key={i}>{c}</p>)
      ) : (
        <p>未指定自定义标准</p>
      )}
    </details>
  );
}
export function Checks({ checks }: { checks: Review["checks"] }) {
  if (!checks?.length) return null;
  const labels = {
    checked: "已核查",
    insufficient: "证据不足",
    missing: "未检查",
    inapplicable: "不适用",
  };
  return (
    <details>
      <summary>
        逐项检查 ·{" "}
        {
          checks.filter(
            (c) => c.status === "missing" || c.status === "insufficient",
          ).length
        }{" "}
        项缺口
      </summary>
      {checks.map((c, i) => (
        <p key={i}>
          <b>
            {c.item}　{labels[c.status]}
          </b>
          <br />
          <small>{routes[c.route] ?? c.route}</small>　{c.reason}
        </p>
      ))}
    </details>
  );
}
interface Props {
  history: Archive;
  catalog: Catalog;
  jump: (e: Evidence) => void;
  load: (id: string) => void;
  select: (version: number) => void;
}
export function Versions({ history, catalog, jump, load, select }: Props) {
  const { editions, run, selected } = history;
  const current = editions[selected - 1];
  const previous = editions[selected - 2];
  const messages = reviewMessages(current);
  const v = current.verdict;
  const deltas = v?.score_changes?.length
    ? v.score_changes
    : previous
      ? compareScores(previous, current)
      : [];
  const stale =
    run.status === "stale" ||
    run.revision !== catalog.revision ||
    run.memory_version !== catalog.memory_version;
  function links(items: Evidence[]) {
    return items.map((e, i) => (
      <button key={i} className="quote" onClick={() => jump(e)}>
        <small>
          {chapterName(catalog, e.chapter_id)} · 版 {e.version} ↗
        </small>
        <span>{e.quote}</span>
      </button>
    ));
  }
  return (
    <section className="editions">
      <div className="spread">
        <label>
          报告版本
          <select
            value={selected}
            onChange={(e) => select(Number(e.target.value))}
          >
            {editions.map((entry) => (
              <option key={entry.report_revision} value={entry.report_revision}>
                第 {entry.report_revision} 版 ·{" "}
                {entry.report_revision === 1
                  ? "初评"
                  : entry.verdict
                    ? verdicts[entry.verdict.decision]
                    : "更新"}{" "}
                · {entry.feedback.length} 条反馈
              </option>
            ))}
          </select>
        </label>
        <button className="green" onClick={() => load(run.run_id)}>
          查看当前报告 ↗
        </button>
      </div>
      <small>
        只读历史　{current.recorded_at && localTime(current.recorded_at)} ·
        稿件版 {run.revision} · 整理版 {run.memory_version}
      </small>
      {stale && <Notice>正文或依赖已变更，此处仅回看历史。</Notice>}
      <SettingsSummary settings={current.settings} />
      <Checks checks={current.checks} />
      <ReviewGaps messages={messages} />
      {current.simulation && (
        <article>
          <small>
            {profiles[current.simulation.profile] ?? "模拟读者"} ·
            模拟体验，非真实反馈
          </small>
          <h3>{current.simulation.impression}</h3>
          <p>{current.simulation.question}</p>
          {links(current.simulation.evidence)}
          <p>{current.simulation.comparison}</p>
        </article>
      )}
      <h3>本版讨论与取舍</h3>
      {!current.feedback.length && <small>本版没有反馈。</small>}
      {current.feedback.map((f, i) => {
        const item = current.findings.find((entry) => entry.id === f.target_id);
        const score = current.assessments.find(
          (entry) => entry.id === f.target_id,
        );
        return (
          <article key={i}>
            <div className="spread">
              <b>
                {authorActions[f.kind] ??
                  (f.kind === "verify" ? "独立复核" : f.kind)}{" "}
                · {item?.dimension ?? score?.dimension ?? "原对象待核"}
              </b>
              {f.run_id && (
                <button className="green" onClick={() => load(f.run_id!)}>
                  查看核查 ↗
                </button>
              )}
            </div>
            {item && <small>{item.judgment}</small>}
            {f.message && <p>{f.message}</p>}
            <small>{localTime(f.created_at)}</small>
          </article>
        );
      })}
      {v && (
        <article>
          <h3>{verdicts[v.decision]}</h3>
          <p>{v.reason}</p>
          {links(v.evidence)}
          {v.common && <p>共识　{v.common}</p>}
          {v.difference && <p>分歧　{v.difference}</p>}
          <small>{v.independence}</small>
        </article>
      )}
      {deltas.length > 0 && (
        <>
          <h3>{previous ? "与上一版对照" : "与原判断对照"}</h3>
          <ScoreChanges items={deltas} />
        </>
      )}
      {current.findings.length > 0 && <h3>原判断与依据</h3>}
      {current.findings.map((item) => (
        <article key={item.id} data-finding={item.id}>
          <small>
            {current.first_screen.includes(item.id) ? "主判断 · " : ""}
            {routes[item.route] ?? item.route} · {kinds[item.kind]} ·{" "}
            {item.dimension} ·{" "}
            {
              {
                verified: "已核",
                pending: "待核",
                failed: "核查失败",
                withdrawn: "撤回",
              }[item.status]
            }
          </small>
          <h4>{item.judgment}</h4>
          <p>{item.effect}</p>
          {item.condition && <p>条件　{item.condition}</p>}
          {item.priority_reason && <p>优先　{item.priority_reason}</p>}
          {item.cost && <p>取舍　{item.cost}</p>}
          {links(item.evidence)}
          {item.counter.length > 0 && (
            <>
              <h4>反证</h4>
              {links(item.counter)}
            </>
          )}
          <p>{item.alternative}</p>
          <p>{item.direction}</p>
          <small>{item.reason}</small>
        </article>
      ))}
      {current.assessments.map((a) => (
        <article key={a.id}>
          <div className="spread">
            <b>{a.dimension}</b>
            <b>{a.score === null ? "未评分" : a.score + "/10"}</b>
          </div>
          <small>{routes[a.route] ?? a.route}</small>
          <p>{messages.reasons.get(a.id) ?? a.reason}</p>
          {a.finding_ids.map((id) => (
            <p key={id}>
              {current.findings.find((f) => f.id === id)?.judgment}
            </p>
          ))}
        </article>
      ))}
    </section>
  );
}
