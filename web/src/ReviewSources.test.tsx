import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { catalogSchema } from "./api";
import { Report } from "./Report";
import { editionSchema, reviewSchema } from "./review";
import { Versions } from "./Versions";

const first = "6d466531-d75a-4e64-b4fa-3262d70e5e8f";
const second = "3888a416-17ff-4e4b-a1cb-296570aef554";
const catalog = catalogSchema.parse({
  id: crypto.randomUUID(),
  title: "书",
  revision: 2,
  catalog_version: 1,
  profile_version: 1,
  memory_version: 0,
  volumes: [],
  chapters: [first, second].map((id) => ({
    id,
    title: "章",
    version: 5,
    volume_id: null,
  })),
  profile: {
    goal: "",
    outline: "",
    genre: "",
    platform: "",
    audience: "",
    characters: "",
    criteria: "",
  },
  imports: [],
});
const original = {
  chapter_id: second,
  version: 3,
  paragraph_id: "weather",
  start: 0,
  end: 4,
  quote: "天放晴了",
};
const support = {
  ...original,
  chapter_id: first,
  version: 2,
  paragraph_id: "parcel",
  start: 1,
  end: 7,
  quote: "他签收了邮包",
  context: "不可展开的上下文",
};
const front = {
  id: "f",
  judgment: "签收时间明确",
  effect: "时间线清楚",
  condition: "",
  priority_reason: "",
  cost: "",
  quote: "放晴",
};
const finding = {
  ...front,
  route: "commercial",
  kind: "keep",
  dimension: "时间",
  alternative: "",
  direction: "",
  evidence: [original],
  counter: [{ ...original, quote: "尚未签收" }],
  status: "verified",
  reason: "",
};
const report = {
  run_id: crypto.randomUUID(),
  status: "complete",
  kind: "review",
  scope: "chapter",
  mode: "",
  chapter_id: second,
  version: 3,
  revision: 2,
  memory_version: 0,
  report_revision: 1,
  parent_id: null,
  created_at: "",
  stage: "",
  error: null,
  request: {},
  coverage: [],
  gaps: [],
  first_screen: ["f"],
  front: [front],
  findings: [finding],
  assessments: [],
  feedback: [],
  changes: [],
  usage: { calls: 0, input_tokens: 0, output_tokens: 0, unknown: 0 },
  model: null,
  verdict: null,
  simulation: null,
};
const actions = { catalog, jump: () => {}, load: () => {} };
function render(checked_support?: typeof support) {
  const response = { ...report, findings: [{ ...finding, checked_support }] };
  const run = reviewSchema.parse(response);
  const editions = [editionSchema.parse(response)];
  expect(run.front).toEqual([front]);
  expect(run.findings[0].evidence).toEqual([original]);
  const html = renderToStaticMarkup(
    <Report {...actions} review={run} busy={false} send={() => {}} />,
  );
  const [main, detail] = html.split('<details class="reasoning">');
  const history = renderToStaticMarkup(
    <Versions
      {...actions}
      history={{ run, editions, selected: 1 }}
      select={() => {}}
    />,
  );
  return { main, detail, history };
}
it("系统核验原文独立定位到先前章节，详情和历史按来源保留引文", () => {
  const { main, detail, history } = render(support);
  expect(main).toContain("系统核验原文");
  expect(main).toContain("第1章 · 版 2　他签收了邮包");
  expect(main).not.toContain("放晴");
  for (const view of [detail, history]) {
    expect(view).toMatch(
      /系统核验原文.*他签收了邮包.*模型原引.*天放晴了.*反证.*尚未签收/s,
    );
  }
  expect(main + detail + history).not.toContain(support.context);
});
it("旧版维持原短引，长核验原文按码点缩略且保留全文", () => {
  const old = render();
  expect(old.main).toContain("第2章 · 版 3　放晴");
  expect(Object.values(old).join("")).not.toMatch(/系统核验原文|模型原引/);
  const quote = "初".repeat(41) + "🌙签收";
  const { main, detail, history } = render({ ...support, quote, end: 45 });
  expect(main).toContain("🌙…");
  expect(detail).toContain(quote);
  expect(history).toContain(quote);
});

it("单个待核主张不隐藏其他已核取舍，分值与依据同源显示", () => {
  const pending = {
    ...finding,
    id: "p",
    status: "pending",
    judgment: "另外待核",
  };
  const run = reviewSchema.parse({
    ...report,
    first_screen: ["p", "f"],
    findings: [pending, finding],
    assessments: [
      {
        id: "commercial.score.0",
        route: "commercial",
        dimension: "连载吸引力",
        score: 7,
        reason: "时间线清楚",
        finding_ids: ["f"],
      },
      {
        id: "commercial.score.1",
        route: "commercial",
        dimension: "其他标准",
        score: null,
        reason: "缺证",
        finding_ids: ["p"],
      },
    ],
  });
  const html = renderToStaticMarkup(
    <Report {...actions} review={run} busy={false} send={() => {}} />,
  );
  expect(html).toContain("仅展示其他已核结论");
  expect(html).toContain("签收时间明确");
  expect(html).toContain("连载吸引力 · 7/10");
  expect(html).toContain("其他标准 · 不评分");
  expect(html).toContain("缺证");
});

it("有可发布主判断时聚合多条限制，保留局部完成、未评分原因与每条原记录", () => {
  const gaps = ["本处依据尚不足", "作者原话：尚不确定", "不同范围仍待核"];
  const run = reviewSchema.parse({
    ...report,
    status: "partial",
    gaps,
    assessments: [
      {
        id: "commercial.score.0",
        route: "commercial",
        dimension: "时间",
        score: null,
        reason: "尚缺本次引文",
        finding_ids: [],
      },
    ],
  });
  const html = renderToStaticMarkup(
    <Report {...actions} review={run} busy={false} send={() => {}} />,
  );
  expect(html).toContain('class="gapDisclosure"');
  expect(html).not.toContain('<details open="" class="gapDisclosure"');
  expect(html).toContain("待核与限制记录 · 3 条");
  expect(html).toContain("本次仅完成部分审读");
  expect(html).toContain(
    '<span class="gapScoreStatus">时间 暂无有效评分</span>',
  );
  expect(html).toContain('<span class="gapScorePreview">尚缺本次引文</span>');
  expect(html.indexOf('class="gapDisclosure"')).toBeLessThan(
    html.indexOf('data-finding="f"'),
  );
  for (const gap of gaps) expect(html).toContain(gap);
  expect(run.gaps).toEqual(gaps);
  expect(run.findings[0].evidence).toEqual([original]);
});

it("没有有效主判断、复核未完成或仅单条记录时不把必要诊断折起", () => {
  const gaps = ["本处依据尚不足", "不同范围仍待核"];
  const cases = [
    { ...report, gaps: [gaps[0]] },
    { ...report, gaps, first_screen: [], front: [] },
    {
      ...report,
      gaps,
      findings: [{ ...finding, status: "pending" }],
      status: "partial",
    },
    { ...report, gaps, kind: "verify", verification: "incomplete" },
  ];
  for (const response of cases) {
    const html = renderToStaticMarkup(
      <Report
        {...actions}
        review={reviewSchema.parse(response)}
        busy={false}
        send={() => {}}
      />,
    );
    expect(html).not.toContain('class="gapDisclosure"');
    for (const gap of response.gaps) expect(html).toContain(gap);
  }
});

it("多个停分状态单独呈现，不随长原因剪裁；仅列当前真实暂停项", () => {
  const long = "眼前材料还不足以确证完整人物动机。".repeat(20);
  const run = reviewSchema.parse({
    ...report,
    status: "partial",
    gaps: [long, "需要原文核对", "其他缺口"],
    assessments: [
      {
        id: "a",
        route: "literary",
        dimension: "共用标准",
        score: null,
        reason: long,
        finding_ids: [],
      },
      {
        id: "b",
        route: "commercial",
        dimension: "共用标准",
        score: null,
        reason: "另一原因",
        finding_ids: [],
      },
      {
        id: "c",
        route: "commercial",
        dimension: "第三项",
        score: 7,
        reason: "绑定不足",
        finding_ids: ["missing"],
      },
      {
        id: "d",
        route: "commercial",
        dimension: "确实有效",
        score: 7,
        reason: "已经核对",
        finding_ids: ["f"],
      },
    ],
  });
  const html = renderToStaticMarkup(
    <Report {...actions} review={run} busy={false} send={() => {}} />,
  );
  const [statuses, rest] = html
    .split('class="gapScoreStatuses"')[1]
    .split('class="gapScorePreview"');
  expect(statuses).toContain("文学编辑 · 共用标准 暂无有效评分");
  expect(statuses).toContain("商业网文编辑 · 共用标准 暂无有效评分");
  expect(statuses).toContain("第三项 依据待核，暂停评分");
  expect(statuses).not.toContain(long);
  expect(statuses).not.toContain("确实有效");
  expect(rest).toContain(long);
  expect(rest).toContain("另一原因");
});
