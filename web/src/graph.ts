import type { Catalog } from "./api";
import type { Memory, Person, Relation } from "./memory";

export interface GraphView {
  root: string;
  selected?: string;
  section: "关系变化" | "人物认知" | "档案";
  page: number;
  group?: string;
  compare: boolean;
  from: number;
  through: number;
  textOnly: boolean;
}

export function startGraph(root: string, count: number): GraphView {
  return {
    root,
    section: "关系变化",
    page: 0,
    compare: false,
    from: 1,
    through: count,
    textOnly: false,
  };
}

export interface Stage {
  edge: Relation;
  start?: number;
  end?: number;
}
export interface Direction {
  outgoing: boolean;
  label: string;
  change: "new" | "shift" | "stable";
}
export interface Pair {
  person: Person;
  history: Stage[];
  current: Stage[];
  arrows: Direction[];
  unresolved: boolean;
}
export function chapterPositions(catalog: Catalog) {
  return new Map(catalog.chapters.map((c, i) => [c.id, i + 1]));
}

// Several observations can remain open when story time is unknown. The diagram
// labels the last written observation of each kind, without ending older stages.
function latest(stages: Stage[], through: number) {
  const byFace = new Map<string, Stage>();
  let unresolved = false;
  for (const stage of stages) {
    if (stage.end && through >= stage.end) continue;
    const key = JSON.stringify([stage.edge.source, stage.edge.visibility]);
    const previous = byFace.get(key);
    if (previous && previous.edge.label !== stage.edge.label) unresolved = true;
    byFace.set(key, stage);
  }
  return { current: [...byFace.values()], unresolved };
}
function directions(stages: Stage[], root: string, view: GraphView) {
  const result: Direction[] = [];
  for (const outgoing of [true, false]) {
    const side = stages.filter((s) => (s.edge.source === root) === outgoing);
    const { current } = latest(side, view.through);
    if (!view.compare) {
      if (current.length)
        result.push({
          outgoing,
          label: current.map((s) => s.edge.label).join(" / "),
          change: "stable",
        });
      continue;
    }
    // Compare each visibility independently. A private shift does not end a public tie.
    const changes: string[] = [];
    let newOnly = true;
    for (const visibility of new Set(side.map((s) => s.edge.visibility))) {
      const slice = side.filter(
        (s) => s.edge.visibility === visibility && s.start !== undefined,
      );
      const prior = slice.filter(
        (s) => s.start! <= view.from && (!s.end || view.from < s.end),
      );
      const transition = slice.filter((s) => s.start! > view.from);
      const ended = slice.some(
        (s) => s.end && s.end > view.from && s.end <= view.through,
      );
      if (!transition.length && !ended) continue;
      if (prior.length) newOnly = false;
      const labels = [...prior.slice(-1), ...transition]
        .map((s) => s.edge.label)
        .filter((label, i, all) => !i || all[i - 1] !== label);
      if (prior.length && labels.length === 1 && !ended) continue;
      if (ended && !slice.some((s) => !s.end || s.end > view.through))
        labels.push("结束");
      changes.push(labels.join(" → "));
    }
    if (changes.length)
      result.push({
        outgoing,
        label: changes.join(" / "),
        change: newOnly ? "new" : "shift",
      });
  }
  return result;
}

export function localGraph(
  memory: Memory,
  positions: Map<string, number>,
  view: GraphView,
  narrow = false,
) {
  const people = new Map(memory.people.map((p) => [p.id, p]));
  const neighbors = new Map<string, Stage[]>();
  let unknown = 0;
  for (const edge of memory.relations) {
    if (edge.source !== view.root && edge.target !== view.root) continue;
    const other = edge.source === view.root ? edge.target : edge.source;
    const initial = edge.start_chapter_id ?? edge.evidence[0]?.chapter_id;
    const start = initial ? positions.get(initial) : undefined;
    const end = edge.end_chapter_id
      ? positions.get(edge.end_chapter_id)
      : undefined;
    if (
      !people.has(other) ||
      other === view.root ||
      (edge.end_chapter_id && !end) ||
      (!start && (view.compare || view.through < positions.size))
    ) {
      unknown++;
      continue;
    }
    if (start && start > view.through) continue;
    if (!neighbors.has(other)) neighbors.set(other, []);
    neighbors.get(other)!.push({ edge, start, end });
  }
  const pairs: Pair[] = [];
  for (const [id, history] of neighbors) {
    history.sort((a, b) => (a.start ?? Infinity) - (b.start ?? Infinity));
    const arrows = directions(history, view.root, view);
    if (view.compare && !arrows.length) continue;
    const { current, unresolved } = latest(history, view.through);
    pairs.push({
      person: people.get(id)!,
      history,
      current,
      arrows,
      unresolved,
    });
  }
  pairs.sort(
    (a, b) =>
      b.arrows.length - a.arrows.length ||
      b.history.length - a.history.length ||
      (b.history.at(-1)?.start ?? 0) - (a.history.at(-1)?.start ?? 0),
  );
  const groups = new Map<string, Pair[]>();
  for (const pair of pairs) {
    const key = pair.person.faction;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(pair);
  }
  const filter =
    view.group !== undefined && groups.has(view.group) ? view.group : undefined;
  const grouped = !view.compare && filter === undefined && groups.size > 1;
  const units = grouped
    ? [...groups.values()]
    : (view.compare || filter === undefined ? pairs : groups.get(filter)!).map(
        (p) => [p],
      );
  const size = narrow ? 2 : 6;
  const pages = Math.max(1, Math.ceil(units.length / size));
  const page = Math.min(view.page, pages - 1);
  const visible = units.slice(page * size, page * size + size);
  const selected =
    visible.flat().find((p) => p.person.id === view.selected) ??
    visible[0]?.[0];
  return {
    groups,
    grouped,
    visible,
    pages,
    page,
    selected,
    pairs,
    unknown,
    narrow,
  };
}

export type Neighborhood = ReturnType<typeof localGraph>;
