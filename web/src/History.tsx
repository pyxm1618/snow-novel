import { useEffect, useState } from "react";
import { z } from "zod";
import {
  api,
  chapterPath,
  localTime,
  chapterSchema,
  operation,
  saveText,
  type Chapter,
  type Body,
} from "./api";
import { Dialog, Notice, useTask } from "./ui";
import type { SyncSession } from "./drafts";

function Preview({ body }: { body: Body }) {
  return (
    <article className="preview">
      <h3>{body.title}</h3>
      {body.paragraphs.map((p) => (
        <p key={p.id}>{p.text || "\u00a0"}</p>
      ))}
    </article>
  );
}
type Props = {
  session: SyncSession;
  close: () => void;
  replace: (chapter: Chapter) => void;
};
export function Compare({
  session,
  local,
  close,
  replace,
}: Props & { local: Body }) {
  const conflict = session.state.conflict!;
  const task = useTask();
  return (
    <Dialog title="对照不同版本" close={close} wide pending={task.busy}>
      <div className="columns conflict">
        {[
          ["共同基础", conflict.base],
          ["这台设备", local],
          ["当前云端", conflict.current],
        ].map(([label, body]) => (
          <div key={String(label)}>
            <div className="spread">
              {String(label)}
              <button onClick={() => saveText(body as Body)}>另存</button>
            </div>
            <Preview body={body as Body} />
          </div>
        ))}
      </div>
      <Notice>{task.error}</Notice>
      <div className="spread">
        <button
          onClick={() =>
            void task.run(async () => {
              if (
                confirm(
                  "采用云端版本将移除此标签页的本机改动。确认已另存所需内容？",
                )
              )
                replace(await session.chooseCloud());
            })
          }
        >
          采用云端稿
        </button>
        <button
          className="primary"
          onClick={() => {
            if (confirm("将本机稿保存为新版本，仍保留原云端历史？")) {
              session.chooseLocal();
              close();
            }
          }}
        >
          将本机稿另存为新版本
        </button>
      </div>
    </Dialog>
  );
}

const history = z
  .object({ version: z.int(), title: z.string(), created_at: z.string() })
  .array();
export function History({ session, close, replace }: Props) {
  const path = chapterPath(session.book, session.cloud.id);
  const [versions, setVersions] = useState<z.infer<typeof history>>([]);
  const [preview, setPreview] = useState<Chapter>(session.cloud);
  const task = useTask();
  useEffect(() => {
    void task.run(async () =>
      setVersions(await api(path + "/history", history)),
    );
  }, [path]);
  return (
    <Dialog title="历史版本" close={close} wide pending={task.busy}>
      <div className="columns history">
        <div className="stack">
          {versions.map((v) => (
            <button
              className={preview.version === v.version ? "active" : ""}
              disabled={task.busy}
              key={v.version}
              onClick={() =>
                void task.run(async () =>
                  setPreview(
                    await api(path + "?version=" + v.version, chapterSchema),
                  ),
                )
              }
            >
              版本 {v.version} · {v.title}
              <br />
              <small>{localTime(v.created_at)}</small>
            </button>
          ))}
        </div>
        <Preview body={preview} />
      </div>
      <Notice>{task.error}</Notice>
      <div className="spread">
        <button onClick={() => saveText(preview)}>另存 TXT</button>
        <button
          className="primary"
          disabled={task.busy || preview.version === session.cloud.version}
          onClick={() =>
            void task.run(async () => {
              if (session.state.dirty) throw new Error("请先完成正文同步");
              if (!confirm("将选定的历史稿恢复为一个新版本？")) return;
              const at = session.generation;
              const restored = await api(path + "/restore", chapterSchema, {
                version: preview.version,
                base_version: session.cloud.version,
                operation_id: operation(),
              });
              if (
                !session.live ||
                at !== session.generation ||
                session.state.dirty ||
                restored.id !== session.cloud.id
              )
                throw new Error("恢复已提交，当前输入仍保留，请先对照云稿");
              replace(restored);
            })
          }
        >
          恢复为新版本
        </button>
      </div>
    </Dialog>
  );
}
