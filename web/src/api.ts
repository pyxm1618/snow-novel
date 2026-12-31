import { z } from "zod";
import { savedStandard } from "./standards";

const uuid = z.uuid(),
  str = z.string(),
  num = z.int().nonnegative();
export const userSchema = z.object({ id: uuid, username: str });
export const bookSchema = z.object({
  id: uuid,
  title: str,
  revision: num,
  catalog_version: num,
  profile_version: num,
  memory_version: num,
});
export const volumeSchema = z.object({ id: uuid, title: str });
const entrySchema = volumeSchema.extend({
  volume_id: uuid.nullable(),
  version: num,
});
const profileText = z.object({
  goal: str,
  outline: str,
  genre: str,
  platform: str,
  audience: str,
  characters: str,
  criteria: str,
});
export const profileSchema = profileText.extend({
  standards: savedStandard.array().optional(),
});
export const importSchema = z.object({
  id: uuid,
  filename: str,
  encoding: z.enum(["utf-8", "gb18030"]),
  size: num,
  sha256: str,
  chunk_size: z.int().positive(),
  received: z.array(num),
  status: z.enum(["uploading", "ready", "failed"]),
  warnings: z.array(str),
  chapter_count: num,
});
export const catalogSchema = bookSchema.extend({
  volumes: volumeSchema.array(),
  chapters: entrySchema.array(),
  profile: profileSchema,
  imports: importSchema.array(),
});
export const paragraphSchema = z.object({
  id: uuid,
  text: str,
  marks: z
    .array(z.object({ start: num, end: num, type: z.enum(["bold", "italic"]) }))
    .optional(),
  indent: num.max(8).optional(),
});
export const bodySchema = z
  .object({ title: str, paragraphs: paragraphSchema.array().min(1) })
  .superRefine(({ paragraphs }, ctx) => {
    const seen = new Set<string>();
    for (const p of paragraphs) {
      if (
        seen.has(p.id) ||
        /[\n\r]/u.test(p.text) ||
        p.marks?.some(
          (m) => m.start >= m.end || m.end > Array.from(p.text).length,
        )
      )
        ctx.addIssue({ code: "custom", message: "正文段落或标记无效" });
      seen.add(p.id);
    }
  });
export const chapterSchema = entrySchema
  .extend({ created_at: str })
  .and(bodySchema);
export const evidenceSchema = z.object({
  chapter_id: uuid.nullable(),
  version: num,
  paragraph_id: str,
  start: num,
  end: num,
  quote: str.min(1),
  context: str.optional(),
});
export const okSchema = z.object({ ok: z.literal(true) });
export type User = z.infer<typeof userSchema>;
export type Catalog = z.infer<typeof catalogSchema>;
export type Profile = z.infer<typeof profileText>;
export type Entry = z.infer<typeof entrySchema>;
export type Chapter = z.infer<typeof chapterSchema>;
export type Body = z.infer<typeof bodySchema>;
export type Paragraph = z.infer<typeof paragraphSchema>;
export type Evidence = z.infer<typeof evidenceSchema>;

export const bookPath = (id: string) => "/books/" + uuid.parse(id);
export const chapterPath = (bookId: string, id: string) =>
  bookPath(bookId) + "/chapters/" + uuid.parse(id);
export const operation = () => crypto.randomUUID();
export const errorText = (error: unknown) =>
  error instanceof Error && !(error instanceof z.ZodError)
    ? error.message
    : "数据格式不正确，请刷新后重试";
export class HttpError extends Error {
  constructor(
    public status: number,
    message: string,
    public payload: unknown,
    public reselect = false,
  ) {
    super(message);
  }
}

let owner: string | undefined;
export function setOwner(id?: string) {
  owner = id;
}
async function request(
  path: string,
  method: string,
  body?: object,
  signal?: AbortSignal,
) {
  const headers: Record<string, string> = { "X-Snow-Novel": "1" };
  if (owner) headers["X-Snow-User"] = owner;
  const bytes = body instanceof Blob;
  if (body)
    headers["Content-Type"] = bytes
      ? "application/octet-stream"
      : "application/json";
  const response = await fetch("/api" + path, {
    method,
    headers,
    signal,
    cache: "no-store",
    credentials: "same-origin",
    redirect: "error",
    body: bytes ? body : body && JSON.stringify(body),
  }).catch((error) => {
    if (signal?.aborted) throw error;
    throw new Error("暂时连不上服务器，请检查网络后重试");
  });
  if (!response.ok) {
    if (response.status === 401 && owner && !path.startsWith("/auth/"))
      window.dispatchEvent(new Event("snow-session-ended"));
    const problem: unknown = await response.json().catch(() => null);
    const detail = z.object({ detail: str }).safeParse(problem);
    throw new HttpError(
      response.status,
      detail.success
        ? detail.data.detail
        : response.status === 422
          ? "请检查输入的格式与长度"
          : "请求未完成（" + response.status + "）",
      problem,
      response.headers.get("X-Review-Reselect") === "required",
    );
  }
  return response;
}
export async function api<T>(
  path: string,
  schema: z.ZodType<T>,
  body?: object,
  method = body ? "POST" : "GET",
  signal?: AbortSignal,
): Promise<T> {
  const response = await request(path, method, body, signal);
  const result = schema.safeParse(await response.json());
  if (!result.success)
    throw new Error(
      "服务器返回的内容不完整，请重试（" +
        result.error.issues[0]?.path.join(".") +
        "）",
    );
  return result.data;
}
export function saveFile(blob: Blob, filename: string) {
  const link = document.createElement("a");
  link.download = filename;
  link.href = URL.createObjectURL(blob);
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}
export function saveText(body: Body) {
  saveFile(
    new Blob(
      [body.title + "\n" + body.paragraphs.map((p) => p.text).join("\n")],
      { type: "text/plain;charset=utf-8" },
    ),
    body.title + ".txt",
  );
}
export async function download(path: string, filename: string) {
  const response = await request(path, "GET");
  if (response.headers.get("content-type")?.includes("application/json"))
    throw new Error("导出文件不可用");
  const expected = response.headers.get("X-Content-SHA256");
  if (!expected) throw new Error("服务器未返回下载校验，请重试");
  const file = await response.blob();
  const digest = await crypto.subtle.digest(
    "SHA-256",
    await file.arrayBuffer(),
  );
  if (
    Array.from(new Uint8Array(digest), (n) =>
      n.toString(16).padStart(2, "0"),
    ).join("") !== expected
  )
    throw new Error("下载内容未通过校验，请重试");
  saveFile(file, filename);
}
const chapterNumbers = new WeakMap<Entry[], Map<string, number>>();
export const chapterName = (catalog: Catalog, id: string | null) => {
  if (!id) return "大纲";
  let numbers = chapterNumbers.get(catalog.chapters);
  if (!numbers) {
    numbers = new Map(
      catalog.chapters.map((entry, index) => [entry.id, index + 1]),
    );
    chapterNumbers.set(catalog.chapters, numbers);
  }
  const index = numbers.get(id);
  return index === undefined ? "原章节" : "第" + index + "章";
};
export function localTime(stamp: string) {
  return new Date(stamp).toLocaleString("zh-CN", { hour12: false });
}
