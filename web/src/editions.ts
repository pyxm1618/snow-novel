import { z } from "zod";
import { api, HttpError } from "./api";
import {
  editionSchema,
  legacyEdition,
  reviewSchema,
  type Edition,
  type Review,
  type ScoreChange,
} from "./review";

export interface Archive {
  run: Review;
  editions: Edition[];
  selected: number;
}

const legacyTrace = z.object({
  reports: legacyEdition.array(),
  events: z
    .object({
      at: z.string().optional(),
      report_revision: z.int().optional(),
      child: z.uuid().optional(),
    })
    .array(),
});

export function legacyHistory(
  run: Pick<Review, "run_id" | "feedback" | "report_revision">,
  trace: z.infer<typeof legacyTrace>,
): Edition[] {
  // Legacy reports were appended sequentially; never infer a missing edition.
  if (trace.reports.length !== run.report_revision)
    throw new Error("历史报告数量与版次不符，请重查");
  if (
    run.feedback.some(
      (f) => !f.report_revision || f.report_revision > run.report_revision,
    )
  )
    throw new Error("旧反馈缺少有效版号，无法还原来源");
  return trace.reports.map((entry, i) => {
    const revision = i + 1;
    const event = trace.events.find((e) => e.report_revision === revision);
    return {
      ...entry,
      report_revision: revision,
      recorded_at: event?.at,
      source_run_id: revision === 1 ? run.run_id : event?.child,
      feedback: run.feedback.filter((f) => f.report_revision === revision),
    };
  });
}
export async function archive(
  path: string,
  current: Review,
  parent = false,
  signal?: AbortSignal,
): Promise<Archive> {
  const id = parent ? current.parent_id : current.run_id;
  if (!id) throw new Error("未找到对应审阅");
  const base = path + "/" + id;
  const run = parent
    ? await api(base, reviewSchema, undefined, "GET", signal)
    : current;
  if (run.run_id !== id) throw new Error("审阅编号不符");
  let editions: Edition[];
  try {
    editions = await api(
      base + "/history",
      editionSchema.array(),
      undefined,
      "GET",
      signal,
    );
  } catch (error) {
    if (!(error instanceof HttpError && error.status === 404)) throw error;
    const trace = await api(
      base + "/trace",
      legacyTrace,
      undefined,
      "GET",
      signal,
    );
    editions = legacyHistory(run, trace);
  }
  if (
    !editions.length ||
    editions.length !== run.report_revision ||
    editions.some(
      (entry, i) =>
        entry.report_revision !== i + 1 ||
        entry.feedback.some((f) => f.report_revision !== entry.report_revision),
    )
  )
    throw new Error("历史报告或反馈版次有变化，请重新读取");
  const predecessor = parent
    ? (current.parent_revision ??
      current.verdict?.parent_revision ??
      editions.find((e) => e.feedback.some((f) => f.run_id === current.run_id))
        ?.report_revision)
    : run.report_revision;
  if (!predecessor || !editions[predecessor - 1])
    throw new Error("无法核实原判断版号，请从审稿记录逐版核查");
  return { run, editions, selected: predecessor };
}

export function compareScores(
  before: Pick<Edition, "assessments">,
  after: Pick<Review, "assessments" | "verdict">,
): ScoreChange[] {
  const target = after.verdict?.target_id;
  const changes: ScoreChange[] = [];
  for (const next of after.assessments) {
    const prev = before.assessments.find(
      (item) =>
        item.id === next.id &&
        item.route === next.route &&
        item.dimension === next.dimension,
    );
    if (!prev) continue;
    changes.push({
      id: next.id,
      route: next.route,
      dimension: next.dimension,
      previous_score: prev.score,
      new_score: next.score,
      previous_reason: prev.reason,
      new_reason: next.reason,
      affected:
        prev.score !== next.score ||
        prev.reason !== next.reason ||
        (!!target && (prev.id === target || prev.finding_ids.includes(target))),
    });
  }
  return changes;
}
