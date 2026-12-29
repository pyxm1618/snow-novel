import { expect, test } from "vitest";
import { recordSchema } from "./memory";
import { recordDetails, recordKind, recordState } from "./recordLabels";

const item = recordSchema.parse({
  id: "sample",
  kind: "object",
  state: "destroyed",
  title: "rule",
  summary: "choice",
  evidence: [],
  source: "local",
});
test("系统标记与作者填写的同名判断分开显示", () => {
  expect(recordDetails(item)).toBe("物件　已毁坏　系统推断");
  expect(recordState({ ...item, author_corrected: true })).toBe("destroyed");
  expect(recordState({ ...item, source: "author" })).toBe("destroyed");
  expect(
    recordDetails({
      ...item,
      kind: "choice",
      state: "uncertain",
      story_time: "intact",
      channel: "heard",
    }),
  ).toBe("选择　待核　intact　heard　系统推断");
  expect(item).toMatchObject({
    title: "rule",
    summary: "choice",
    kind: "object",
    state: "destroyed",
  });
});
test("不改未知字段，不把消息接收等同于事实", () => {
  expect(recordKind("constructor")).toBe("constructor");
  expect(recordState({ ...item, state: "作者待定" })).toBe("作者待定");
  expect(
    recordDetails({ ...item, kind: "听到", state: "heard", source: "model" }),
  ).toBe("听到　系统推断");
  expect(
    recordDetails({ ...item, kind: "别称", state: "candidate" }),
  ).toContain("待核");
});

test("仅沿用系统判断时显示中文，未知状态和作者原文保持原样", () => {
  const retained = recordSchema.parse({
    ...item,
    author_corrected: true,
    system_state: true,
  });
  expect(recordDetails(retained)).toBe("物件　已毁坏");
  expect(recordState({ ...retained, state: "unclassified" })).toBe(
    "unclassified",
  );
  expect(recordState({ ...retained, system_state: false })).toBe("destroyed");
  expect(recordState({ ...retained, source: "author" })).toBe("destroyed");
});
