import { z } from "zod";
import type { Catalog } from "./api";

const str = z.string();
export const personRef = z.object({
  id: z.uuid(),
  kind: z.enum(["memory", "author"]),
  name: str,
  label: str,
});
export const standard = z.object({
  dimension: str,
  question: str,
  positive_signs: str,
  negative_signs: str,
  anchors: z.object({ "6": str, "8": str, "10": str }),
});
export const savedStandard = standard.extend({
  person: personRef.nullish(),
  version: z.int().positive(),
});
export const sources = {
  default: "综合审读",
  book: "全书",
  character: "人物",
  run: "本次",
};
const applied = savedStandard.extend({
  source: z.enum(["default", "book", "character", "run"]),
});
export const effectiveStandard = applied.extend({
  route: str,
  id: str,
  applies_to: str,
  scope: str,
  chapter_type: str,
});
export const standardChange = z.object({
  dimension: str,
  before: applied.nullable(),
  after: applied.nullable(),
});
const intentField = z.object({
  text: str,
  source: z.enum(["unknown", "author", "suggested", "removed"]),
});
export const intentSchema = z.object({
  original: str,
  effective: str.optional(),
  profile_version: z.int().nonnegative(),
  source: str,
  effect: intentField,
  check: intentField,
});
export type Intent = z.infer<typeof intentSchema>;
export const previewSchema = z.object({
  profile_version: z.int().nonnegative(),
  suggestions: standard.extend({ reason: str }).array(),
  people: personRef.array(),
  intent: intentSchema,
  standards: effectiveStandard.array(),
  changes: standardChange.array(),
  criteria: str.array(),
  inherited: applied.array(),
});
export type Standard = z.infer<typeof standard>;
export type SavedStandard = z.infer<typeof savedStandard>;
export type Effective = z.infer<typeof effectiveStandard>;
export type StandardChange = z.infer<typeof standardChange>;
export type PersonRef = z.infer<typeof personRef>;
export type Preview = z.infer<typeof previewSchema>;
export type DraftRules = {
  text?: string;
  edits: Standard[];
  removals: string[];
  person?: PersonRef;
  intent?: { effect?: string; check?: string };
};
export const emptyDraft: DraftRules = { edits: [], removals: [] };
export const names = (value: string) =>
  value
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);
export function profileForSave(
  previous: Catalog["profile"],
  current: Catalog["profile"],
) {
  if (!current.standards || current.criteria === previous.criteria)
    return current;
  const kept = new Set(names(current.criteria));
  const removed = new Set(
    names(previous.criteria).filter((name) => !kept.has(name)),
  );
  if (!removed.size) return current;
  // Only names the author actually removed from the book-level list are retired.
  return {
    ...current,
    standards: current.standards.filter(
      (s) => s.person || !removed.has(s.dimension),
    ),
  };
}
export const identity = (person?: PersonRef | null) =>
  person ? person.kind + "." + person.id : "";
export function editsFor(draft: DraftRules, rule: Standard): DraftRules {
  const dimension = rule.dimension;
  let text = draft.text;
  if (text !== undefined && !names(text).includes(dimension))
    text = [...names(text), dimension].join("\n");
  return {
    ...draft,
    text,
    edits: [
      ...draft.edits.filter((s) => s.dimension !== dimension),
      standard.parse(rule),
    ],
    removals: draft.removals.filter((s) => s !== dimension),
  };
}
export function removeRule(draft: DraftRules, dimension: string): DraftRules {
  return {
    ...draft,
    text:
      draft.text === undefined
        ? undefined
        : names(draft.text)
            .filter((s) => s !== dimension)
            .join("\n"),
    edits: draft.edits.filter((s) => s.dimension !== dimension),
    removals: [...new Set([...draft.removals, dimension])],
  };
}
