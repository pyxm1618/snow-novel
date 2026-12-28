import type { JSONContent } from "@tiptap/core";
import type { Node as PMNode } from "@tiptap/pm/model";
import type { Body, Paragraph, Evidence } from "./api";

export const length = (text: string) => Array.from(text).length;
export function utf16ToPoint(text: string, offset: number) {
  if (
    !Number.isInteger(offset) ||
    offset < 0 ||
    offset > text.length ||
    (offset > 0 &&
      /[\ud800-\udbff]/.test(text[offset - 1]) &&
      /[\udc00-\udfff]/.test(text[offset]))
  )
    throw new Error("选区端点截断字符");
  return length(text.slice(0, offset));
}
export function pointToUtf16(text: string, offset: number) {
  const chars = Array.from(text);
  if (!Number.isInteger(offset) || offset < 0 || offset > chars.length)
    throw new Error("段内位置已失效");
  return chars.slice(0, offset).join("").length;
}
export function documentJSON(body: Body): JSONContent {
  return {
    type: "doc",
    content: body.paragraphs.map(({ id, text, marks = [], indent = 0 }) => {
      const chars = Array.from(text);
      const edges = [
        ...new Set([
          0,
          chars.length,
          ...marks.flatMap((mark) => [mark.start, mark.end]),
        ]),
      ].sort((a, b) => a - b);
      const content = edges.slice(1).map((end, i) => {
        const start = edges[i];
        const active = marks.filter((m) => m.start <= start && m.end >= end);
        return {
          type: "text",
          text: chars.slice(start, end).join(""),
          marks: [...new Set(active.map((m) => m.type))].map((type) => ({
            type,
          })),
        };
      });
      return { type: "paragraph", attrs: { id, indent }, content };
    }),
  };
}
export function paragraphs(doc: PMNode) {
  const result: Paragraph[] = [];
  doc.forEach((node) => {
    const marks: NonNullable<Paragraph["marks"]> = [];
    let offset = 0;
    node.forEach((child) => {
      const end = offset + length(child.textContent);
      for (const mark of child.marks) {
        const type = mark.type.name;
        if (type !== "bold" && type !== "italic")
          throw new Error("无法保存当前样式");
        const prev = marks.findLast((m) => m.type === type);
        if (prev && prev.end === offset) prev.end = end;
        else marks.push({ type, start: offset, end });
      }
      offset = end;
    });
    result.push({
      id: node.attrs.id,
      text: node.textContent,
      indent: node.attrs.indent,
      marks,
    });
  });
  return result;
}
export type Point = { paragraph_id: string; offset: number };
export type Selection = { start: Point; end: Point; text: string };
export function point(doc: PMNode, pos: number): Point {
  const resolved = doc.resolve(pos);
  if (!resolved.parent.isTextblock) throw new Error("请在正文内选择文字");
  return {
    paragraph_id: resolved.parent.attrs.id,
    offset: utf16ToPoint(resolved.parent.textContent, resolved.parentOffset),
  };
}
export function locate(doc: PMNode, anchor: Point) {
  let position: number | undefined;
  doc.forEach((node, offset) => {
    if (node.attrs.id === anchor.paragraph_id)
      position = offset + 1 + pointToUtf16(node.textContent, anchor.offset);
  });
  if (position === undefined) throw new Error("原段已变化，请重新定位");
  return position;
}
export function selected(doc: PMNode, from: number, to: number): Selection {
  return {
    start: point(doc, from),
    end: point(doc, to),
    text: doc.textBetween(from, to, "\n"),
  };
}
export function cite(
  body: Body,
  chapter_id: string,
  version: number,
  selection: Selection,
): Evidence[] {
  const first = body.paragraphs.findIndex(
    (p) => p.id === selection.start.paragraph_id,
  );
  const last = body.paragraphs.findIndex(
    (p) => p.id === selection.end.paragraph_id,
  );
  if (first < 0 || first > last) throw new Error("选区段落已经变化");
  const rows = body.paragraphs.slice(first, last + 1).map((p, i) => {
    const start = i === 0 ? selection.start.offset : 0;
    const end = i === last - first ? selection.end.offset : length(p.text);
    return {
      chapter_id,
      version,
      paragraph_id: p.id,
      start,
      end,
      quote: p.text.slice(
        pointToUtf16(p.text, start),
        pointToUtf16(p.text, end),
      ),
      context: p.text,
    };
  });
  if (
    rows.map((r) => r.quote).join("\n") !== selection.text ||
    !selection.text.trim()
  )
    throw new Error("请重新选择有效的原句");
  return rows.filter((r) => r.quote.trim());
}
export function quoteRange(p: Paragraph, e: Evidence) {
  const start = pointToUtf16(p.text, e.start),
    end = pointToUtf16(p.text, e.end);
  if (
    p.id !== e.paragraph_id ||
    !e.quote ||
    p.text.slice(start, end) !== e.quote
  )
    throw new Error("引文与原段不符，不能定位，请重查");
  return { start, end };
}
