import { describe, it, expect } from "vitest";
import type { Catalog, Entry } from "./api";
import { activity, bandsFor } from "./Threads";
import { chapterPositions } from "./graph";
import { recordSchema, type Thread } from "./memory";

const chapters: Entry[] = Array.from({ length: 1200 }, (_, i) => ({
  id: "c" + (i + 1),
  version: 1,
  title: "",
  volume_id: "v" + Math.floor(i / 100),
}));
const catalog: Catalog = {
  id: "b",
  title: "test",
  chapters,
  revision: 1,
  memory_version: 1,
  catalog_version: 1,
  profile_version: 1,
  imports: [],
  volumes: Array.from({ length: 12 }, (_, i) => ({
    id: "v" + i,
    title: "卷" + (i + 1),
  })),
  profile: {
    genre: "",
    audience: "",
    platform: "",
    goal: "",
    outline: "",
    criteria: "",
    characters: "",
  },
};
const timeline: Thread = {
  title: "test",
  kind: "main",
  summary: "",
  state: "待核",
  id: "line",
  goal: "",
  events: [
    [1, "action"],
    [550, "pause"],
    [1109, "mention"],
    [1150, "information"],
    [1190, "mention"],
    [1198, "mention"],
    [2000, "payoff"],
  ].map(([n, kind]) =>
    recordSchema.parse({
      chapter_id: "c" + n,
      kind: String(kind),
      id: "q" + n,
      title: "",
      summary: "",
      evidence: [],
    }),
  ),
};
describe("跨卷故事线", () => {
  it("只按已定位的实质事件计推进，暂缓和提及不当作推进", () => {
    const bands = bandsFor(catalog, chapters);
    expect(bands).toHaveLength(12);
    const all = activity(timeline, chapterPositions(catalog), bands, true);
    expect(all.cells[11]).toHaveLength(4);
    expect(all.events).toHaveLength(7);
    expect(all.status).toBe("仅提及 2 次");
    expect(all.recent).toBe(1150);
    const scope = activity(
      timeline,
      chapterPositions(catalog),
      bands.slice(2, 7),
      false,
    );
    expect(scope.events).toHaveLength(1);
    expect(scope.status).toBe("已暂停");
    expect(scope.recent).toBeUndefined();
  });
  it("单卷、无卷按连续章段拆带，窄区间保留目录序号", () => {
    expect(
      bandsFor(catalog, chapters.slice(203, 205)).map((b) => b.first),
    ).toEqual([204, 205]);
    const flat = chapters.map((c) => ({ ...c, volume_id: null }));
    const bands = bandsFor({ ...catalog, chapters: flat }, flat);
    expect(bands).toHaveLength(12);
    expect(bands[11]).toMatchObject({ first: 1101, last: 1200 });
    expect(bandsFor(catalog, [])).toEqual([]);
  });
});
