import { expect, it } from "vitest";
import { compareScores, legacyHistory } from "./editions";
import { legacyEdition } from "./review";

const assessment = (id: string, score: number | null, route = "literary") => ({
  id,
  route,
  dimension: id,
  score,
  reason: "已查原文",
  finding_ids: ["f1"],
});
it("旧报告对比按分项编号、视角和维度逐项匹配，保留未变与撤分", () => {
  const before = {
    assessments: [
      assessment("行文", 7),
      assessment("节奏", 7),
      assessment("追读", 7, "commercial"),
    ],
  };
  const after = {
    assessments: [
      assessment("节奏", null),
      assessment("追读", 7, "commercial"),
      assessment("行文", 6),
    ],
    verdict: null,
  };
  expect(
    compareScores(before, after).map((item) => [
      item.id,
      item.previous_score,
      item.new_score,
      item.affected,
    ]),
  ).toEqual([
    ["节奏", 7, null, true],
    ["追读", 7, 7, false],
    ["行文", 7, 6, true],
  ]);
  expect(
    compareScores(before, {
      ...after,
      assessments: [assessment("行文", 6, "commercial")],
    }),
  ).toEqual([]);
});
it("只还原明确绑定版号的旧反馈，拒绝缺版记录", () => {
  const report = legacyEdition.parse({
    first_screen: [],
    gaps: [],
    findings: [],
    assessments: [assessment("行文", 7)],
    verdict: null,
  });
  const feedback = {
    target_id: "行文",
    message: "请补原文",
    kind: "challenge",
    run_id: null,
    created_at: "2026-01-01",
    report_revision: 1,
  };
  const run = { run_id: "initial", feedback: [feedback], report_revision: 2 };
  const trace = { reports: [report, report], events: [] };
  const editions = legacyHistory(run, trace);
  expect(editions[0].feedback).toEqual([feedback]);
  expect(editions[1].feedback).toEqual([]);
  expect(() => legacyHistory(run, { reports: [report], events: [] })).toThrow(
    /数量与版次不符/,
  );
  expect(() =>
    legacyHistory(
      { ...run, feedback: [{ ...feedback, report_revision: undefined }] },
      trace,
    ),
  ).toThrow(/缺少有效版号/);
});
