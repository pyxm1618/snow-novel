import { useState } from "react";
import {
  HttpError,
  api,
  bookPath,
  download,
  importSchema,
  operation,
  type Catalog,
} from "./api";
import { Notice, useTask } from "./ui";

export function ImportBook({
  catalog,
  refresh,
}: {
  catalog: Catalog;
  refresh: () => Promise<void>;
}) {
  const task = useTask();
  const [encoding, setEncoding] = useState("utf-8");
  const [file, setFile] = useState<File>();
  const [progress, setProgress] = useState("");
  const base = bookPath(catalog.id) + "/imports";
  async function upload() {
    if (!file || !file.size) throw new Error("请选择有内容的 TXT 文件");
    const bytes = await file.arrayBuffer();
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    const sha256 = Array.from(new Uint8Array(digest), (n) =>
      n.toString(16).padStart(2, "0"),
    ).join("");
    const existing = catalog.imports.find(
      (r) =>
        r.sha256 === sha256 &&
        r.encoding === encoding &&
        r.status === "uploading",
    );
    const opKey = "snow.import." + catalog.id + "." + sha256 + "." + encoding;
    const operation_id = sessionStorage.getItem(opKey) ?? operation();
    sessionStorage.setItem(opKey, operation_id);
    let receipt = existing
      ? await api(base + "/" + existing.id, importSchema)
      : await api(base, importSchema, {
          filename: file.name,
          size: file.size,
          sha256,
          operation_id,
          encoding,
        });
    if (receipt.status === "failed") {
      sessionStorage.removeItem(opKey);
      throw new Error("此前导入未能通过核对，请重新提交");
    }
    const path = base + "/" + receipt.id;
    const total = Math.ceil(file.size / receipt.chunk_size);
    const sent = new Set(receipt.received);
    for (let i = 0; i < total; i++) {
      if (sent.has(i)) continue;
      setProgress("上传原稿 · " + sent.size + " / " + total + " 片");
      const chunk = file.slice(
        i * receipt.chunk_size,
        (i + 1) * receipt.chunk_size,
      );
      receipt = await api(path + "/chunks/" + i, importSchema, chunk, "PUT");
      if (!receipt.received.includes(i))
        throw new Error("服务器没有确认收到第 " + (i + 1) + " 片，请重新提交");
      sent.add(i);
    }
    setProgress("正在核对原件和分章结果");
    try {
      receipt = await api(path + "/publish", importSchema, {
        catalog_version: catalog.catalog_version,
      });
    } catch (error) {
      if (error instanceof HttpError && error.status === 422)
        sessionStorage.removeItem(opKey);
      throw error;
    }
    if (receipt.status === "failed") sessionStorage.removeItem(opKey);
    if (
      receipt.status !== "ready" ||
      receipt.sha256 !== sha256 ||
      receipt.size !== file.size
    )
      throw new Error("原稿尚未核对完成，请重查导入状态");
    sessionStorage.removeItem(opKey);
    await refresh();
  }
  return (
    <section className="stack">
      {!catalog.chapters.length && catalog.volumes.length > 0 && (
        <Notice>已有分卷，请在空白作品中导入原稿。</Notice>
      )}
      {!catalog.chapters.length && !catalog.volumes.length && (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            void task.run(upload);
          }}
        >
          <div>
            <h3>导入旧稿</h3>
            <small>
              导入原始 TXT，保留可下载的原件。中断后重新选择同一文件续传。
            </small>
          </div>
          <input
            type="file"
            required
            aria-label="原稿 TXT"
            accept=".txt,text/plain"
            onChange={(e) => setFile(e.target.files?.[0])}
          />
          <div className="spread">
            <select
              aria-label="原稿编码"
              value={encoding}
              onChange={(e) => setEncoding(e.target.value)}
            >
              <option value="utf-8">UTF-8</option>
              <option value="gb18030">GB18030 / GBK</option>
            </select>
            <button className="primary" disabled={task.busy}>
              导入并分章
            </button>
          </div>
          {task.busy && <small>{progress || "核对原稿"}</small>}
        </form>
      )}
      {catalog.imports.map((item) => (
        <div key={item.id}>
          <div className="spread">
            <b>{item.filename}</b>
            <button
              onClick={() =>
                void task.run(() =>
                  download(base + "/" + item.id + "/original", item.filename),
                )
              }
            >
              下载原件
            </button>
          </div>
          <small>
            {item.status === "ready"
              ? "原文已入库 · " + item.chapter_count + " 章"
              : item.status === "failed"
                ? "导入失败"
                : "已收 " + item.received.length + " 片"}
          </small>
          {item.warnings.map((warning, i) => (
            <Notice key={i}>{warning}</Notice>
          ))}
        </div>
      ))}
      <Notice>{task.error}</Notice>
    </section>
  );
}
