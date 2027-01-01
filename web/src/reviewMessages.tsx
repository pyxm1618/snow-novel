import { routes, type Review } from "./review";
import { Notice } from "./ui";

type ReportContent = Pick<Review, "gaps" | "assessments">;

// fail_candidate emits a receipt and ordinal. Never search free text for IDs.
const blocked =
  /^(focused|literary|commercial|free)\.[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.[1-9]\d* · 禁止替写或推测真实平台数据$/;
const explanation = "审稿意见涉及替写或推测真实平台数据，已拦截。";

const laneLabels = new Map([
  ["commercial", "商业审读"],
  ["literary", "文学审读"],
  ["focused", "专项审读"],
  ["independent", "独立复核"],
]);

export function reviewMessages({ gaps, assessments }: ReportContent) {
  const receipts = new Map<string, string>();
  for (const gap of gaps) {
    const match = blocked.exec(gap);
    if (match) receipts.set(gap, match[1]);
  }
  const grouped = new Map<string, Set<string>>();
  const summaries = new Set<string>();
  const reasons = new Map<string, string>();
  const originals = new Set(receipts.keys());
  const dimensions = new Set<string>();
  for (const a of assessments) {
    if (a.score !== null) continue;
    const summary = a.dimension + " 暂无有效评分。" + a.reason;
    const lane = laneLabels.get(a.route);
    if (
      lane &&
      (a.reason.startsWith(lane + "核验后没有可用于评分的意见。") ||
        a.reason === lane + "未交意见，也未说明逐项缺证原因") &&
      gaps.includes(a.reason) &&
      gaps.includes(summary)
    ) {
      const labels = grouped.get(a.reason) ?? new Set<string>();
      labels.add(a.dimension);
      grouped.set(a.reason, labels);
      summaries.add(summary);
      continue;
    }
    // A missing grade inherits the lane's gaps joined with a full-width semicolon.
    const parts = a.reason.split("；");
    const matches = (part: string) => receipts.get(part) === a.route;
    if (!parts.some(matches)) continue;
    const other = parts.filter((part) => !matches(part)).join("；");
    if (gaps.includes(summary)) {
      originals.add(summary);
      dimensions.add(routes[a.route] + " · " + a.dimension);
    }
    reasons.set(a.id, "相关意见已拦截，详见上方拦截记录。" + other);
  }
  return {
    gaps: gaps
      .filter((g) => !originals.has(g) && !summaries.has(g))
      .map((g) => {
        const labels = grouped.get(g);
        return labels ? [...labels].join("、") + " 暂未评分。" + g : g;
      }),
    scoreRecords: [...grouped.keys(), ...summaries],
    originals: [...originals],
    dimensions: [...dimensions],
    reasons,
  };
}

export function ReviewGaps({
  messages,
  compact,
}: {
  messages: ReturnType<typeof reviewMessages>;
  compact?: {
    count: number;
    scoreWarnings: {
      id: string;
      label: string;
      status: string;
      reason?: string;
    }[];
  };
}) {
  const records = (
    <>
      {messages.originals.length > 0 && (
        <>
          <Notice>
            {messages.dimensions.length > 0 &&
              messages.dimensions.join("、") + " 暂未评分。"}
            {explanation}
          </Notice>
          <details>
            <summary>查看拦截记录</summary>
            {messages.originals.map((line) => (
              <p key={line}>{line}</p>
            ))}
          </details>
        </>
      )}
      {messages.gaps.map((gap, i) => (
        <Notice key={i}>{gap}</Notice>
      ))}
      {messages.scoreRecords.length > 0 && (
        <details>
          <summary>查看未评分记录</summary>
          {messages.scoreRecords.map((line) => (
            <p key={line}>{line}</p>
          ))}
        </details>
      )}
    </>
  );
  if (!compact) return records;
  return (
    <details className="gapDisclosure">
      <summary>
        <span>
          待核与限制记录 · {compact.count} 条
          {messages.originals.length > 0 && " · 含拦截记录"}
          {" · 查看完整记录"}
        </span>
        {compact.scoreWarnings.length > 0 && (
          <span className="gapScoreStatuses">
            {compact.scoreWarnings.map((score) => (
              <span className="gapScoreStatus" key={score.id}>
                {score.label} {score.status}
              </span>
            ))}
          </span>
        )}
        {compact.scoreWarnings.some((score) => score.reason) && (
          <span className="gapScorePreview">
            {compact.scoreWarnings
              .filter((score) => score.reason)
              .map((score) =>
                compact.scoreWarnings.length === 1
                  ? score.reason
                  : score.label + "：" + score.reason,
              )
              .join("；")}
          </span>
        )}
      </summary>
      <div className="gapRecords">{records}</div>
    </details>
  );
}

// Comparisons may include the preceding edition's reason without its gap list.
export function ScoreReason({
  route,
  score,
  reason,
}: Pick<Review["assessments"][number], "route" | "score" | "reason">) {
  if (score !== null) return reason;
  const parts = reason.split("；");
  const other = parts.filter((part) => blocked.exec(part)?.[1] !== route);
  if (other.length === parts.length) return reason;
  return (
    <>
      {other.join("；")}
      <details>
        <summary>相关意见已拦截</summary>
        {reason}
      </details>
    </>
  );
}
