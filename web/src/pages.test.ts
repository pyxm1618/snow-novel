import { expect, it } from "vitest";
import { mergePages } from "./pages";
import { memorySchema, type Memory } from "./memory";

function page(id: string): Memory {
  const evidence = [
    {
      chapter_id: id,
      version: 1,
      paragraph_id: id,
      start: 0,
      end: 1,
      quote: "伞",
    },
  ];
  const entry = {
    id: "a",
    title: "借伞",
    kind: "event",
    summary: "约定",
    evidence,
    counter: evidence,
  };
  return memorySchema.parse({
    revision: 3,
    memory_version: 2,
    model_enabled: false,
    progress: {
      total: 2,
      done: 2,
      pending: 0,
      failed: 0,
      model_done: 0,
      gaps: [],
    },
    summary: "全书",
    questions: [],
    people: [
      {
        id: "p",
        name: "阿棠",
        aliases: ["小棠"],
        faction: "渡口",
        summary: "曾相遇",
        evidence,
        analysis: [entry],
        followed: false,
      },
    ],
    threads: [
      {
        id: "t",
        title: "借伞",
        kind: "支线",
        summary: "约定",
        state: "推进",
        events: [entry],
      },
    ],
    knowledge: [],
    alerts: [entry],
    events: [],
    goals: [],
    world: [],
    relations: [],
    hooks: [],
  });
}
const chapters = [
  { id: "00000000-0000-4000-8000-000000000001" },
  { id: "00000000-0000-4000-8000-000000000002" },
];
it("跨页合并同一身份证据，重合反证去重，不按姓名拼接，不叠加进度", () => {
  const a = page("00000000-0000-4000-8000-000000000001"),
    b = page("00000000-0000-4000-8000-000000000002");
  b.people.push({ ...b.people[0], id: "q" });
  b.alerts[0].evidence.push(...a.alerts[0].evidence);
  const merged = mergePages([a, b], chapters);
  expect(merged.people.map((p) => p.id)).toEqual(["p", "q"]);
  expect(merged.threads[0].events).toHaveLength(1);
  expect(merged.people[0].analysis?.[0].counter).toHaveLength(2);
  expect(merged.threads[0].events[0].evidence.map((e) => e.chapter_id)).toEqual(
    [
      "00000000-0000-4000-8000-000000000001",
      "00000000-0000-4000-8000-000000000002",
    ],
  );
  expect(merged.alerts[0].evidence).toHaveLength(2);
  expect(merged.progress.total).toBe(2);
});
it("同一位置异文或换版拒绝拼接", () => {
  const a = page("00000000-0000-4000-8000-000000000001"),
    b = page("00000000-0000-4000-8000-000000000001");
  b.people[0].evidence[0].quote = "风";
  expect(() => mergePages([a, b], chapters)).toThrow(/引文/);
  expect(() => mergePages([a, { ...b, memory_version: 7 }], chapters)).toThrow(
    /版本/,
  );
  expect(() => mergePages([a, { ...b, revision: 7 }], chapters)).toThrow(
    /版本/,
  );
});
