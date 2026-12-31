import { z } from "zod";
import { effectiveStandard, intentSchema, standardChange } from "./standards";
import { evidenceSchema } from "./api";
import type { Selection } from "./text";
const str = z.string(),
  num = z.int(),
  evidence = evidenceSchema.array();
export const scopes = {
  chapter: "本章",
  selection: "选段",
  range: "指定区间",
  volume: "分卷",
  book: "全书",
  character: "人物",
  storyline: "故事线",
  outline: "大纲",
};
export const kinds = {
  keep: "值得留",
  revisit: "再看看",
  question: "存疑",
  proofread: "文字校对",
  conflict: "设定冲突",
  plan: "计划偏差",
};
export const routes: Record<string, string> = {
  literary: "文学编辑",
  commercial: "商业网文编辑",
  free: "编辑特别意见",
  focused: "指定标准",
  reader: "模拟读者",
  independent: "独立复核",
  "literary.prefix": "文学前文",
  "commercial.prefix": "商业前文",
  "free.prefix": "自由审读前文",
  "focused.prefix": "专项前文",
  "reader.prefix": "模拟读者前文",
  "independent.prefix": "独立复核前文",
};
export const states = {
  queued: "排队中",
  running: "审读中",
  blocked: "尚未获准",
  failed: "未完成",
  uncertain: "调用用量待核",
  partial: "部分完成",
  complete: "已完成",
  stale: "现稿未复核",
  cancelled: "已取消",
};
export const runNames = {
  review: "审稿",
  reader: "模拟读者",
  verify: "独立复核",
  challenge: "质疑与追问",
  rereview: "改后复审",
};
export const changes = {
  resolved: "已解决",
  persists: "仍在",
  new: "新增",
  recurred: "复发",
  unverified: "未复核",
};
export const authorActions: Record<string, string> = {
  useful: "有用",
  missing: "遗漏证据",
  incorrect: "判断有误",
  adopt: "采纳",
  keep: "保留",
  intentional: "有意安排",
  defer: "暂缓",
  reopen: "重新打开",
  challenge: "质疑",
  goal: "补充目标",
  plan: "未来计划",
  evidence: "正文反证",
};
export const verdicts = {
  uphold: "维持原判断",
  modify: "修改原判断",
  withdraw: "撤回原判断",
  disagree: "保留分歧",
  unknown: "证据不足",
};
export const summarySchema = z.object({
  run_id: z.uuid(),
  status: z.enum(statesKeys(states)),
  kind: z.enum(statesKeys(runNames)),
  scope: z.enum(statesKeys(scopes)),
  mode: str,
  chapter_id: str.nullable(),
  version: num.nullable(),
  revision: num,
  memory_version: num,
  report_revision: num,
  parent_id: z.uuid().nullable(),
  parent_revision: num.nullish(),
  created_at: str,
  stage: str,
  error: str.nullable(),
});
function statesKeys<T extends object>(values: T) {
  return Object.keys(values) as (keyof T & string)[];
}
export const frontSchema = z.object({
  id: str,
  judgment: str,
  effect: str,
  condition: str,
  priority_reason: str,
  cost: str,
  quote: str,
});
const finding = z.object({
  id: str,
  route: str,
  kind: z.enum(statesKeys(kinds)),
  dimension: str,
  judgment: str,
  effect: str,
  condition: str,
  alternative: str,
  direction: str,
  cost: str,
  priority_reason: str,
  evidence,
  checked_support: evidenceSchema.optional(),
  counter: evidence,
  status: z.enum(["verified", "pending", "withdrawn", "failed"]),
  reason: str,
});
const score = z.number().min(0).max(10).nullable();
const delta = z.object({
  id: str,
  route: str,
  dimension: str,
  previous_score: score,
  new_score: score,
  previous_reason: str,
  new_reason: str,
  affected: z.boolean(),
});
const settings = z.object({
  version: num,
  profile_version: num,
  goal: str,
  goal_source: z.enum(["book", "override", "cleared", "feedback"]),
  criteria: str.array(),
  criteria_source: z.enum(["book", "character", "override", "cleared"]),
  standards: effectiveStandard.array().optional(),
  changes: standardChange.array().optional(),
  intent: intentSchema.nullish(),
});
const checks = z.array(
  z.object({
    route: str,
    item: str,
    status: z.enum(["checked", "insufficient", "inapplicable", "missing"]),
    reason: str,
  }),
);
export const reviewSchema = summarySchema.extend({
  settings: settings.nullish(),
  verification: z
    .enum(["none", "pending", "incomplete", "complete"])
    .optional(),
  checks: checks.optional(),
  front: frontSchema.array().optional(),
  request: z.record(str, z.unknown()),
  coverage: z.array(
    z.object({ route: str, total: num, completed: num, missing: str.array() }),
  ),
  gaps: str.array(),
  first_screen: str.array(),
  findings: finding.array(),
  assessments: z.array(
    z.object({
      id: str,
      route: str,
      dimension: str,
      score,
      reason: str,
      finding_ids: str.array(),
      criterion_id: str.nullish(),
    }),
  ),
  feedback: z.array(
    z.object({
      target_id: str,
      kind: str,
      message: str,
      report_revision: num.optional(),
      created_at: str,
      run_id: str.nullable(),
    }),
  ),
  changes: z.array(
    z.object({
      previous_id: str.nullable(),
      current_id: str.nullable(),
      status: z.enum(statesKeys(changes)),
      reason: str,
    }),
  ),
  usage: z.object({
    calls: num,
    input_tokens: num,
    output_tokens: num,
    unknown: num,
  }),
  model: str.nullable(),
  verdict: z
    .object({
      target_id: str,
      decision: z.enum(statesKeys(verdicts)),
      reason: str,
      common: str,
      difference: str,
      independence: str,
      previous_score: score,
      parent_revision: num.nullish(),
      score_changes: delta.array().optional(),
      previous_ids: str.array().optional(),
      current_ids: str.array().optional(),
      new_score: score,
      evidence,
    })
    .nullable(),
  simulation: z
    .object({
      profile: str,
      impression: str,
      question: str,
      comparison: str,
      evidence,
    })
    .nullable(),
});
export const legacyEdition = reviewSchema
  .pick({
    first_screen: true,
    front: true,
    findings: true,
    assessments: true,
    verdict: true,
    gaps: true,
    settings: true,
    checks: true,
    simulation: true,
  })
  .partial({ simulation: true });
export const editionSchema = legacyEdition.extend({
  report_revision: num.positive(),
  recorded_at: str.nullish(),
  feedback: reviewSchema.shape.feedback,
  source_run_id: z.uuid().nullish(),
});
export type Edition = z.infer<typeof editionSchema>;
export type ScoreChange = z.infer<typeof delta>;
export const traceSchema = z.object({
  calls: z.array(
    z.object({
      id: str,
      stage: str,
      route: str,
      model: str,
      status: str,
      input_tokens: num.nullable(),
      output_tokens: num.nullable(),
      input_hash: str,
    }),
  ),
  decisions: z.array(
    z.object({ id: str, status: str, reason: str, target_id: str.nullable() }),
  ),
  seals: z.unknown().array(),
  target: z.unknown().array(),
  dependencies: z.unknown().array(),
  reports: legacyEdition.array().optional(),
});
export type Review = z.infer<typeof reviewSchema>;
export type Summary = z.infer<typeof summarySchema>;
export type Finding = z.infer<typeof finding>;
export type ReviewStart = {
  scope: keyof typeof scopes;
  subject?: string;
  person?: import("./standards").PersonRef;
  selection?: Selection;
};
export type Send = (action: string, body: object) => void;
