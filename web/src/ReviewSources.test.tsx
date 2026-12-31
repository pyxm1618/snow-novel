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
