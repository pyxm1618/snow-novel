import { z } from "zod";
import {
  api,
  bodySchema,
  chapterPath,
  chapterSchema,
  errorText,
  HttpError,
  operation,
  type Body,
  type Chapter,
} from "./api";

const writeSchema = z.object({
  base_version: z.int(),
  operation_id: z.uuid(),
  body: bodySchema,
});
const draftSchema = z.object({
  key: z.string(),
  owner: z.uuid(),
  book: z.uuid(),
  chapter: z.uuid(),
  at: z.number(),
  edit: writeSchema,
  pending: writeSchema.optional(),
});
export type Draft = z.infer<typeof draftSchema>;
type Write = Draft["edit"];
export type Conflict = { current: Chapter; base: Chapter };
export type SaveState = {
  dirty: boolean;
  local: boolean;
  syncing: boolean;
  version: number;
  message: string;
  conflict?: Conflict;
};
const tab = operation();
function storageKey(owner: string, book: string, chapter: string) {
  let device = localStorage.getItem("snow.device");
  if (!device) {
    device = operation();
    localStorage.setItem("snow.device", device);
  }
  // Reopening a chapter in the same tab creates another independent manuscript.
  return [owner, book, chapter, device, tab, operation()].join("/");
}
async function transact<T>(
  mode: IDBTransactionMode,
  run: (store: IDBObjectStore) => IDBRequest<T>,
): Promise<T> {
  const db = await new Promise<IDBDatabase>((resolve, reject) => {
    const open = indexedDB.open("snow-novel", 1);
    open.onupgradeneeded = () =>
      open.result
        .createObjectStore("chapters", { keyPath: "key" })
        .createIndex("owner", "owner");
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
    open.onblocked = () => reject(new Error("本机草稿库被其他页面占用"));
  });
  try {
    return await new Promise<T>((resolve, reject) => {
      const tx = db.transaction("chapters", mode);
      const request = run(tx.objectStore("chapters"));
      tx.oncomplete = () => resolve(request.result);
      tx.onabort = () => reject(tx.error ?? new Error("本机写入中断"));
    });
  } finally {
    db.close();
  }
}
export async function listDrafts(owner: string) {
  const rows = await transact("readonly", (s) =>
    s.index("owner").getAll(owner),
  );
  return draftSchema
    .array()
    .parse(rows)
    .filter((d) => d.owner === owner)
    .sort((a, b) => b.at - a.at);
}
export async function forgetDraft(draft: Draft) {
  await transact("readwrite", (s) => {
    const get = s.get(draft.key);
    get.onsuccess = () => {
      // A live tab may have written again while the author was reading this copy.
      if (
        get.result?.owner === draft.owner &&
        get.result.book === draft.book &&
        get.result.chapter === draft.chapter &&
        get.result.edit.operation_id === draft.edit.operation_id
      )
        s.delete(draft.key);
    };
    return get;
  });
}
export async function sendWrite(path: string, write: Write) {
  const { body, ...meta } = write;
  const result = await api(path, chapterSchema, { ...meta, ...body }, "PUT");
  if (
    result.version < write.base_version ||
    result.title !== body.title ||
    result.paragraphs.length !== body.paragraphs.length ||
    result.paragraphs.some(
      (p, i) =>
        p.id !== body.paragraphs[i].id || p.text !== body.paragraphs[i].text,
    )
  )
    throw new Error("回执与本次正文不符，已保留本机稿");
  return result;
}
export class SyncSession {
  state: SaveState;
  private draft?: Draft;
  private active?: Promise<void>;
  private storing = Promise.resolve();
  private timer?: number;
  private cacheError = false;
  private closed = false;
  private composing = false;
  composition(start: boolean) {
    this.composing = start;
    if (start) window.clearTimeout(this.timer);
    else if (this.draft) this.schedule();
  }
  private lastKey?: string;
  constructor(
    readonly owner: string,
    readonly book: string,
    public cloud: Chapter,
    private notify: (state: SaveState) => void,
    private saved: (chapter: Chapter, operationId: string) => void,
    private write = sendWrite,
  ) {
    this.state = {
      dirty: false,
      local: false,
      syncing: false,
      version: cloud.version,
      message: "",
    };
  }
  private patch(fields: Partial<SaveState>) {
    this.state = { ...this.state, ...fields };
    if (!this.closed) this.notify(this.state);
  }
  private store(retire?: Draft) {
    const draft = this.draft;

    this.storing = this.storing.then(async () => {
      try {
        if (draft) {
          if (!draft.key) throw new Error("本机储存不可用");
          await transact("readwrite", (s) => s.put(draft));
        } else if (retire) await forgetDraft(retire);
        this.cacheError = false;
        if (draft === this.draft) this.patch({ local: !!draft });
      } catch {
        this.cacheError = true;
        this.patch({
          local: false,
          message: draft
            ? "本机写入失败，离开前请另存"
            : "本机旧稿清理失败，请检查草稿箱",
        });
      }
    });
    return this.storing;
  }
  private compose(edit: Write, pending?: Write) {
    let key = this.lastKey;
    if (!key) {
      try {
        key = storageKey(this.owner, this.book, this.cloud.id);
        this.lastKey = key;
      } catch {
        key = "";
      }
    }
    this.draft = {
      key,
      owner: this.owner,
      book: this.book,
      chapter: this.cloud.id,
      at: Date.now(),
      edit,
      pending,
    };
    this.patch({ dirty: true, local: false });
    void this.store();
  }
  private edits = 0;
  get generation() {
    return this.edits;
  }
  get live() {
    return !this.closed && !this.composing;
  }
  change(body: Body) {
    this.edits++;
    const edit = {
      base_version: this.draft?.edit.base_version ?? this.cloud.version,
      operation_id: operation(),
      body,
    };
    this.compose(edit, this.draft?.pending);
    this.schedule();
  }
  recover(copy: Draft) {
    if (
      copy.owner !== this.owner ||
      copy.book !== this.book ||
      copy.chapter !== this.cloud.id
    )
      throw new Error("草稿归属不符");
    this.compose(copy.edit, copy.pending);
    this.schedule();
  }
  private schedule() {
    window.clearTimeout(this.timer);
    if (!this.state.conflict && !this.closed && !this.composing)
      this.timer = window.setTimeout(() => void this.flush(), 650);
  }
  private async sync() {
    const draft = this.draft;
    if (!draft || this.state.conflict) return;
    const pending = draft.pending ?? draft.edit;
    if (
      !pending.body.title.trim() ||
      Array.from(pending.body.title).length > 256
    ) {
      this.patch({ message: "请填写 1 至 256 字章名" });
      return;
    }
    this.patch({ syncing: true, message: "" });
    if (!draft.pending) this.compose(draft.edit, pending);
    await this.storing;
    try {
      const result = await this.write(
        chapterPath(this.book, this.cloud.id),
        pending,
      );
      if (result.id !== this.cloud.id)
        throw new Error("章号与回执不符，请重试");
      this.cloud = result;
      const newer = this.draft!.edit.operation_id !== pending.operation_id;
      if (newer) {
        this.compose({ ...this.draft!.edit, base_version: result.version });
      } else {
        const confirmed = this.draft;
        this.draft = undefined;
        await this.store(confirmed);
      }
      this.patch({
        version: result.version,
        dirty: !!this.draft,
        message: this.cacheError ? "本机存储异常" : "",
      });
      if (!this.closed) this.saved(result, pending.operation_id);
    } catch (error) {
      if (error instanceof HttpError && error.status === 409) {
        const conflict = z
          .object({ base: chapterSchema, current: chapterSchema })
          .safeParse(error.payload);
        if (conflict.success && conflict.data.current.id === this.cloud.id) {
          this.patch({
            conflict: conflict.data,
            message: "发现另一份修改，已暂停同步",
          });
          return;
        }
      }
      if (
        error instanceof HttpError &&
        error.status >= 400 &&
        error.status < 500 &&
        error.status !== 401 &&
        this.draft
      )
        this.compose(this.draft.edit);
      this.patch({
        message: errorText(error) + (this.cacheError ? "，请另存" : ""),
      });
    } finally {
      this.patch({ syncing: false });
    }
  }
  async flush(): Promise<boolean> {
    window.clearTimeout(this.timer);
    if (this.active) await this.active;
    while (
      !this.active &&
      this.draft &&
      !this.state.conflict &&
      !this.closed &&
      !this.composing
    ) {
      this.active = this.sync();
      await this.active;
      this.active = undefined;
      if (this.state.message) break;
    }
    return !this.draft;
  }
  chooseLocal() {
    if (!this.state.conflict || !this.draft) return;
    this.cloud = this.state.conflict.current;
    this.patch({ conflict: undefined, version: this.cloud.version });
    this.compose({
      ...this.draft.edit,
      base_version: this.cloud.version,
      operation_id: operation(),
    });
    void this.flush();
  }
  async chooseCloud() {
    if (!this.state.conflict) throw new Error("冲突状态已改变");
    this.cloud = this.state.conflict.current;
    const discarded = this.draft;
    this.draft = undefined;
    await this.store(discarded);
    this.patch({
      conflict: undefined,
      dirty: false,
      version: this.cloud.version,
    });
    return this.cloud;
  }
  async canLeave() {
    if (!this.live) return false;
    const at = this.edits;
    if (await this.flush())
      return this.live && at === this.edits && !this.state.dirty;
    await this.storing;
    return (
      this.live &&
      at === this.edits &&
      this.state.local &&
      window.confirm(
        "尚未同步，已存本机。下次可从书架的本机草稿恢复。继续离开？",
      )
    );
  }
  close() {
    this.closed = true;
    window.clearTimeout(this.timer);
  }
}
