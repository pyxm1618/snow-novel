import { describe, expect, it } from "vitest";
import { localGraph, startGraph } from "./graph";
import { memorySchema } from "./memory";

const positions = new Map([
  ["a", 1],
  ["b", 2],
  ["c", 3],
]);
const view = startGraph("0", 3);
function sample(count: number) {
  return memorySchema.parse({
    model_enabled: false,
    revision: 1,
    memory_version: 1,
    progress: {
      done: 3,
      model_done: 0,
      pending: 0,
      failed: 0,
      gaps: [],
      total: 3,
    },
    summary: "",
    questions: [],
    threads: [],
    hooks: [],
    knowledge: [],
    events: [],
    alerts: [],
    world: [],
    goals: [],
    people: Array.from({ length: count }, (_, i) => ({
      id: String(i),
      name: "甲",
      faction: "队" + (i % 9),
      aliases: [],
      summary: "",
      evidence: [],
      followed: false,
    })),
    relations: Array.from({ length: Math.max(0, count - 1) }, (_, i) => ({
      id: "r" + i,
      source: "0",
      target: String(i + 1),
      label: "跟随",
      start_chapter_id: "a",
      visibility: "公开",
      summary: "",
      evidence: [],
    })),
  });
}
describe("定向关系", () => {
  it("按表里和方向对照，起章含、止章不含，同章转折仍可见", () => {
    const memory = sample(2);
    const edge = memory.relations[0];
    memory.relations.push(
      {
        ...edge,
        id: "s",
        visibility: "私下",
        label: "质疑",
        end_chapter_id: "b",
      },
      {
        ...edge,
        id: "t",
        visibility: "私下",
        label: "试探",
        start_chapter_id: "b",
        end_chapter_id: "b",
      },
      {
        ...edge,
        id: "u",
        visibility: "私下",
        label: "背叛",
        start_chapter_id: "b",
      },
      {
        ...edge,
        id: "v",
        source: "1",
        target: "0",
        label: "质问",
        start_chapter_id: "c",
      },
    );
    const pair = localGraph(memory, positions, {
      ...view,
      compare: true,
      through: 2,
    }).selected!;
    expect(pair.current.map((s) => s.edge.label)).toEqual(["跟随", "背叛"]);
    expect(pair.arrows).toEqual([
      { outgoing: true, label: "质疑 → 试探 → 背叛", change: "shift" },
    ]);
    expect(
      localGraph(memory, positions, { ...view, compare: true, from: 2 })
        .selected?.arrows,
    ).toEqual([{ outgoing: false, label: "质问", change: "new" }]);
  });
  it("重复的同向关系不制造变化，未知先后保留所有依据并明确待核", () => {
    const memory = sample(2);
    memory.relations.push({
      ...memory.relations[0],
      id: "repeat",
      start_chapter_id: "b",
    });
    expect(
      localGraph(memory, positions, { ...view, compare: true }).pairs,
    ).toHaveLength(0);
    memory.relations.push({
      ...memory.relations[0],
      id: "different",
      start_chapter_id: "c",
      label: "质疑",
    });
    const selected = localGraph(memory, positions, view).selected!;
    expect(selected.history).toHaveLength(3);
    expect(selected.current.map((stage) => stage.edge.label)).toEqual(["质疑"]);
    expect(selected.unresolved).toBe(true);
  });
  it("不从缺失章号推断变化，单人和空书无虚构邻居", () => {
    for (const n of [0, 1])
      expect(localGraph(sample(n), positions, view).visible).toEqual([]);
    const memory = sample(2);
    memory.relations[0].start_chapter_id = undefined;
    expect(
      localGraph(memory, positions, { ...view, compare: true }),
    ).toMatchObject({ unknown: 1, pairs: [] });
    expect(localGraph(memory, positions, view).pairs).toHaveLength(1);
  });
  it("同名分别保留，360 人聚合展开翻页无遗漏", () => {
    const memory = sample(360);
    const result = localGraph(memory, positions, view);
    expect(result.visible).toHaveLength(6);
    expect(result.pages).toBe(2);
    const ids = new Set<string>();
    for (const group of result.groups.keys()) {
      const { pages } = localGraph(memory, positions, { ...view, group });
      for (let page = 0; page < pages; page++) {
        const rows = localGraph(memory, positions, {
          ...view,
          group,
          page,
        }).visible.flat();
        expect(rows.length).toBeLessThanOrEqual(6);
        rows.forEach((pair) => ids.add(pair.person.id));
      }
    }
    expect(ids.size).toBe(359);
  });
});
