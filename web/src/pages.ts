import { z } from "zod";
import { api, bookPath, type Catalog, type Evidence } from "./api";
import { memorySchema, type Memory, type MemoryRecord } from "./memory";

const pageSchema = memorySchema.extend({
  page_info: z.object({
    page: z.int().positive(),
    page_size: z.int().positive(),
    total_chapters: z.int().nonnegative(),
    chapter_ids: z.uuid().array(),
    next_page: z.int().positive().nullable(),
    section: z.literal("all"),
  }),
});

function combine<T extends { id: string }>(
  items: T[],
  join: (group: T[]) => T,
) {
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const group = groups.get(item.id);
    if (group) group.push(item);
    else groups.set(item.id, [item]);
  }
  return Array.from(groups.values(), join);
}

export function mergePages(
  pages: Memory[],
  chapters: { id: string }[],
): Memory {
  const first = pages[0];
  if (
    !first ||
    pages.some(
      (p) =>
        p.revision !== first.revision ||
        p.memory_version !== first.memory_version,
    )
  )
    throw new Error("分页版本不一致，请重新读取");
  const positions = new Map(chapters.map((chapter, i) => [chapter.id, i]));
  function anchors(items: Evidence[]) {
    const unique = new Map<string, Evidence>();
    for (const e of items) {
      if (e.chapter_id && !positions.has(e.chapter_id))
        throw new Error("引文不属于当前目录");
      const key = [
        e.chapter_id,
        e.version,
        e.paragraph_id,
        e.start,
        e.end,
      ].join(":");
      const prev = unique.get(key);
      if (prev && prev.quote !== e.quote)
        throw new Error("相同位置的引文不一致");
      if (!prev) unique.set(key, e);
    }
    return [...unique.values()].sort(
      (a, b) =>
        (positions.get(a.chapter_id!) ?? -1) -
        (positions.get(b.chapter_id!) ?? -1),
    );
  }
  function quoted<T extends { evidence: Evidence[] }>(items: T[]): T {
    return {
      ...items[0],
      evidence: anchors(items.flatMap((item) => item.evidence)),
    };
  }
  function records(items: MemoryRecord[]) {
    return combine(items, (group) => ({
      ...quoted(group),
      counter: anchors(group.flatMap((item) => item.counter ?? [])),
    }));
  }
  return {
    ...first,
    people: combine(
      pages.flatMap((p) => p.people),
      (group) => ({
        ...quoted(group),
        analysis: records(group.flatMap((p) => p.analysis ?? [])),
      }),
    ),
    relations: combine(
      pages.flatMap((p) => p.relations),
      quoted,
    ),
    threads: combine(
      pages.flatMap((p) => p.threads),
      (group) => ({
        ...group[0],
        events: records(group.flatMap((t) => t.events)),
      }),
    ),
    hooks: combine(
      pages.flatMap((p) => p.hooks),
      quoted,
    ),
    world: records(pages.flatMap((p) => p.world)),
    events: records(pages.flatMap((p) => p.events)),
    alerts: records(pages.flatMap((p) => p.alerts)),
    knowledge: records(pages.flatMap((p) => p.knowledge)),
    goals: records(pages.flatMap((p) => p.goals)),
  };
}

export async function loadLibrary(
  catalog: Catalog,
  signal: AbortSignal,
  progress: (count: number) => void,
) {
  const size = 24;
  const pages: Memory[] = [];
  const total = catalog.chapters.length;
  let loaded = 0;
  do {
    signal.throwIfAborted();
    const number = pages.length + 1;
    const params = new URLSearchParams({
      section: "all",
      page: String(number),
      page_size: String(size),
      revision: String(catalog.revision),
      memory_version: String(catalog.memory_version),
    });
    const { page_info: info, ...view } = await api(
      bookPath(catalog.id) + "/memory?" + params,
      pageSchema,
      undefined,
      "GET",
      signal,
    );
    signal.throwIfAborted();
    const expected = catalog.chapters.slice(loaded, loaded + size);
    if (
      view.revision !== catalog.revision ||
      view.memory_version !== catalog.memory_version ||
      info.page !== number ||
      info.page_size !== size ||
      info.total_chapters !== total ||
      info.chapter_ids.length !== expected.length ||
      expected.some((c, i) => info.chapter_ids[i] !== c.id) ||
      info.next_page !== (loaded + size < total ? number + 1 : null)
    )
      throw new Error("资料分页与当前书稿不一致，请重试");
    loaded += expected.length;
    pages.push(view);
    progress(loaded);
  } while (loaded < total);
  return mergePages(pages, catalog.chapters);
}
