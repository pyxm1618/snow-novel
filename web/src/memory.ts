import { z } from "zod";
import { evidenceSchema, type Evidence, type Catalog } from "./api";

const str = z.string(),
  optional = str.nullish().transform((v) => v ?? undefined);
const sources = evidenceSchema.array();
export const recordSchema = z.object({
  id: str,
  title: str,
  kind: str,
  summary: str,
  evidence: sources,
  counter: sources.optional(),
  person_id: optional,
  source: optional,
  author_corrected: z.boolean().optional(),
  system_state: z.boolean().optional(),
  state: optional,
  channel: optional,
  story_time: optional,
  story_order: z.number().optional(),
  scope_id: optional,
  before: optional,
  after: optional,
  cost: optional,
  reason: optional,
  chapter_id: optional,
});
export const identityFlags = {
  ambiguous: z.boolean().optional(),
  candidates: z.array(z.object({ id: str, name: str })).optional(),
};
const personSchema = z.object({
  ...identityFlags,
  id: str,
  name: str,
  aliases: str.array(),
  faction: str,
  summary: str,
  evidence: sources,
  followed: z.boolean(),
  analysis: recordSchema.array().optional(),
  merged_from: z.array(z.object({ id: str, name: str })).optional(),
});
const relationSchema = z.object({
  id: str,
  source: str,
  target: str,
  label: str,
  visibility: str,
  summary: str,
  evidence: sources,
  start_chapter_id: optional,
  end_chapter_id: optional,
  before: optional,
  motive: optional,
  cost: optional,
});
const threadSchema = z.object({
  id: str,
  title: str,
  kind: str,
  summary: str,
  state: str,
  events: recordSchema.array(),
  goal: optional,
  people: str.array().optional(),
});
const hookSchema = z.object({
  id: str,
  title: str,
  kind: str,
  state: str,
  summary: str,
  planned_chapter_id: optional,
  thread_id: optional,
  followed: z.boolean(),
  evidence: sources,
  reminder: optional,
  remind_on: optional,
  deadline: optional,
});
export const versionSchema = z.object({
  revision: z.int(),
  memory_version: z.int(),
});
export const memorySchema = versionSchema.extend({
  model_enabled: z.boolean(),
  progress: z.object({
    total: z.int(),
    done: z.int(),
    model_done: z.int(),
    failed: z.int(),
    pending: z.int(),
    gaps: str.array(),
  }),
  summary: str,
  questions: str.array(),
  people: personSchema.array(),
  threads: threadSchema.array(),
  hooks: hookSchema.array(),
  world: recordSchema.array(),
  knowledge: recordSchema.array(),
  alerts: recordSchema.array(),
  events: recordSchema.array(),
  goals: recordSchema.array(),
  relations: relationSchema.array(),
});
export type Memory = z.infer<typeof memorySchema>;
export type MemoryRecord = z.infer<typeof recordSchema>;
export type Person = z.infer<typeof personSchema>;
export type Relation = z.infer<typeof relationSchema>;
export type Thread = z.infer<typeof threadSchema>;
export type Hook = z.infer<typeof hookSchema>;
export interface MemoryProps {
  catalog: Catalog;
  chapterId: string;
  memory: Memory;
  jump: (e: Evidence, excerptOnly?: boolean) => void;
  correct: (changes: object) => Promise<void>;
  review: (
    scope: "character" | "storyline",
    subject: string,
    person?: Person,
  ) => void;
  close: () => void;
}
export interface RelationProps extends MemoryProps {
  personId: string;
}
export interface ThreadProps extends MemoryProps {
  threadId?: string;
}
