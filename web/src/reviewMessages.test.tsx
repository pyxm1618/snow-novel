import { expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { reviewMessages, ReviewGaps, ScoreReason } from "./reviewMessages";

const id = "focused.e3a51cc8-9e02-46e5-9302-c6fe9365d38a.1";
const reason = id + " · 禁止替写或推测真实平台数据";
const grade = {
  id: "focused.score.0",
  route: "focused",
  dimension: "叙述距离",
  score: null,
  finding_ids: [],
  reason,
};
const summary = "叙述距离 暂无有效评分。" + reason;

it("当前与冻结报告合并拦截原因，保留原始回执和未评分分项", () => {
  const report = {
    gaps: [reason, summary, "没有足够依据形成定论"],
    assessments: [grade],
  };
  const snapshot = structuredClone(report);
  const messages = reviewMessages(report);
  expect(messages.gaps).toEqual(["没有足够依据形成定论"]);
  expect(messages.originals).toEqual([reason, summary]);
  expect(messages.dimensions).toEqual(["指定标准 · 叙述距离"]);
  expect(messages.reasons.get(grade.id)).toMatch(/^相关意见已拦截/);
  const html = renderToStaticMarkup(<ReviewGaps messages={messages} />);
  expect(html.split("<details>")[0]).not.toContain(id);
  expect(html).toContain(summary);
  expect(report).toEqual(snapshot);
});

it("多条回执和多个分项保留其他未评分原因与标准原文", () => {
  const second = reason.replace(".1 ·", ".2 ·");
  const mixed = [reason, "缺少前文", second].join("；");
  const assessments = [
    { ...grade, reason: mixed },
    { ...grade, id: "focused.score.1", dimension: id, reason: mixed },
  ];
  const messages = reviewMessages({
    gaps: [
      reason,
      second,
      "缺少前文",
      ...assessments.map((a) => a.dimension + " 暂无有效评分。" + mixed),
    ],
    assessments,
  });
  expect(messages.dimensions).toEqual([
    "指定标准 · 叙述距离",
    "指定标准 · " + id,
  ]);
  expect(messages.gaps).toEqual(["缺少前文"]);
  for (const a of assessments) {
    expect(messages.reasons.get(a.id)).toContain("缺少前文");
    expect(messages.reasons.get(a.id)).not.toContain(id);
  }
});

it("不改引文、其他诊断、未知路别、评分依据或不匹配的摘要", () => {
  const gaps = [
    "引文：" + reason,
    reason + "。",
    id + " · 待核",
    reason.replace("focused", "custom"),
    summary,
  ];
  expect(reviewMessages({ gaps, assessments: [grade] }).gaps).toEqual(gaps);
  const other = reviewMessages({
    gaps: [reason, summary],
    assessments: [
      { ...grade, score: 8 },
      { ...grade, route: "free" },
    ],
  });
  expect(other.reasons.size).toBe(0);
  expect(other.gaps).toEqual([summary]);
});

it("跨版本分数对照仅折叠同路未评分的系统诊断", () => {
  const render = (score: number | null, route = "focused") =>
    renderToStaticMarkup(
      <ScoreReason reason={reason} route={route} score={score} />,
    );
  expect(render(null)).toContain("<details>");
  expect(render(null)).toContain(reason);
  expect(render(8)).toBe(reason);
  expect(render(null, "free")).toBe(reason);
});

const missing = "商业审读核验后没有可用于评分的意见。引文与前提相反，请复核。";
const commercial = {
  ...grade,
  route: "commercial",
  id: "commercial.score.0",
  dimension: "连载吸引力",
  reason: missing,
};
const line = commercial.dimension + " 暂无有效评分。" + missing;

it("只合并同路、同维度且原因全文相同的系统遗漏，保留原记录与其他警告", () => {
  const warning = "关键前提待核，已暂停关联结论与分数。";
  const gaps = [missing, warning, line];
  const messages = reviewMessages({ gaps, assessments: [commercial] });
  expect(messages.gaps).toEqual(["连载吸引力 暂未评分。" + missing, warning]);
  expect(messages.scoreRecords).toEqual([missing, line]);
  expect(messages.reasons.size).toBe(0);
  const html = renderToStaticMarkup(<ReviewGaps messages={messages} />);
  expect(html.split("<details>")[0].split(missing)).toHaveLength(2);
  expect(html).toContain(line);
});

it("同因跨维度合并，分路保留不同原因及已有拦截记录", () => {
  const next = {
    ...commercial,
    id: "commercial.score.1",
    dimension: "人物选择",
  };
  const different = {
    ...grade,
    dimension: "人物选择",
    reason: "专项审读未交意见，也未说明逐项缺证原因",
  };
  const messages = reviewMessages({
    gaps: [
      missing,
      line,
      "人物选择 暂无有效评分。" + missing,
      different.reason,
      "人物选择 暂无有效评分。" + different.reason,
      reason,
      summary,
    ],
    assessments: [
      commercial,
      next,
      different,
      { ...grade, id: "focused.score.2" },
    ],
  });
  expect(messages.gaps).toEqual([
    "连载吸引力、人物选择 暂未评分。" + missing,
    "人物选择 暂未评分。" + different.reason,
  ]);
  expect(messages.originals).toEqual([reason, summary]);
});

it("不同原因、不同路别、已有评分、缺失明细或作者原话不合并", () => {
  for (const item of [
    { ...commercial, score: 8 },
    { ...commercial, route: "focused" },
    { ...commercial, dimension: "另一项" },
    { ...commercial, reason: missing + "！" },
  ]) {
    expect(
      reviewMessages({ gaps: [missing, line], assessments: [item] }).gaps,
    ).toEqual([missing, line]);
  }
  for (const gaps of [
    [missing],
    [line],
    [missing, line + "！"],
    [missing + "！", line],
  ]) {
    expect(reviewMessages({ gaps, assessments: [commercial] }).gaps).toEqual(
      gaps,
    );
  }
  const quote = "作者原话：" + missing;
  const gaps = [quote, "连载吸引力 暂无有效评分。" + quote];
  expect(
    reviewMessages({ gaps, assessments: [{ ...commercial, reason: quote }] })
      .gaps,
  ).toEqual(gaps);
});
