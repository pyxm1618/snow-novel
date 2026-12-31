import { describe, it, expect } from "vitest";
import { operation, bodySchema, type Body } from "./api";
import {
  cite,
  documentJSON,
  pointToUtf16,
  quoteRange,
  utf16ToPoint,
} from "./text";

describe("稿件锚点", () => {
  const first = operation(),
    last = operation();
  const text = "东𠀀🌙e\u0301西";
  const body: Body = {
    title: "测试",
    paragraphs: [
      {
        id: first,
        text,
        indent: 2,
        marks: [
          { type: "italic", start: 1, end: 4 },
          { type: "bold", start: 2, end: 5 },
        ],
      },
      { id: operation(), text: "" },
      { id: last, text: "路。" },
    ],
  };
  it("中文、扩展字、表情和组合字符逐码点往返", () => {
    for (let i = 0; i <= Array.from(text).length; i++)
      expect(utf16ToPoint(text, pointToUtf16(text, i))).toBe(i);
    expect(() => utf16ToPoint(text, 2)).toThrow();
    expect(() => pointToUtf16(text, 7)).toThrow();
    expect(() => pointToUtf16(text, -1)).toThrow();
  });
  it("交叠强调按码点切片，保留段号与空行", () => {
    const result = documentJSON(body);
    expect(result.content?.[0].content?.map((n) => n.text)).toEqual([
      "东",
      "𠀀",
      "🌙e",
      "\u0301",
      "西",
    ]);
    expect(result.content?.[0].content?.[2].marks?.map((m) => m.type)).toEqual([
      "italic",
      "bold",
    ]);
    expect(result.content?.[1].content).toEqual([]);
    expect(result.content?.[2].attrs?.id).toBe(last);
  });
  it("跨段定位不以同句替代原段", () => {
    const id = operation();
    const range = {
      start: { paragraph_id: first, offset: 1 },
      end: { paragraph_id: last, offset: 1 },
      text: "𠀀🌙e\u0301西\n\n路",
    };
    const hits = cite(body, id, 4, range);
    expect(
      hits.map((hit) => [hit.version, hit.start, hit.end, hit.quote]),
    ).toEqual([
      [4, 1, 6, "𠀀🌙e\u0301西"],
      [4, 0, 1, "路"],
    ]);
    expect(quoteRange(body.paragraphs[0], hits[0])).toEqual({
      start: 1,
      end: text.length,
    });
    expect(() => quoteRange({ id: operation(), text }, hits[0])).toThrow();
    expect(() => cite(body, id, 4, { ...range, text: "不同内容" })).toThrow();
  });
  it("重复段号、越界标记均拒绝", () => {
    expect(bodySchema.safeParse(body).success).toBe(true);
    expect(
      bodySchema.safeParse({
        ...body,
        paragraphs: [body.paragraphs[0], body.paragraphs[0]],
      }).success,
    ).toBe(false);
    expect(
      bodySchema.safeParse({
        ...body,
        paragraphs: [{ ...body.paragraphs[0], text: "东" }],
      }).success,
    ).toBe(false);
  });
});
