import { expect, test } from "vitest";
import { editsFor, emptyDraft, profileForSave, removeRule } from "./standards";
const sample = {
  dimension: "视角",
  question: "谁听到钟声？",
  positive_signs: "能确定信息来源",
  negative_signs: "把后来知道的当成现场所知",
  anchors: { "6": "视角清楚", "8": "距离有意变化", "10": "换角度会失去悬念" },
  version: 2,
};
const scoped = {
  ...sample,
  person: {
    kind: "author" as const,
    id: "40000000-0000-4000-a000-000000000042",
    name: "余冬",
    label: "掌柜",
  },
};
const profile = {
  genre: "",
  audience: "",
  characters: "",
  outline: "",
  goal: "",
  platform: "",
  criteria: "视角\n节奏",
  standards: [
    sample,
    scoped,
    { ...sample, dimension: "节奏" },
    { ...sample, dimension: "另存的细则" },
  ],
};
test("只改大纲不影响任何标准，删除全书名称只退掉对应书级细则", () => {
  const updated = profileForSave(profile, { ...profile, outline: "潮声" });
  expect(updated.standards).toEqual(profile.standards);
  expect(
    profileForSave(updated, { ...updated, criteria: "节奏" }).standards,
  ).toEqual(profile.standards.slice(1));
  const legacy = { ...profile, standards: undefined };
  expect(
    profileForSave(legacy, { ...legacy, outline: "雪" }).standards,
  ).toBeUndefined();
});
test("编辑后保留单项完整更改，逐项移除不混入别的标准", () => {
  const draft = editsFor({ ...emptyDraft, text: "节奏" }, sample);
  expect(draft.text).toBe("节奏\n视角");
  expect(draft.edits[0]).not.toHaveProperty("version");
  const revised = editsFor(draft, { ...sample, question: "听觉变化了吗？" });
  expect(revised.edits).toHaveLength(1);
  expect(removeRule(revised, "视角")).toMatchObject({
    text: "节奏",
    edits: [],
    removals: ["视角"],
  });
});
