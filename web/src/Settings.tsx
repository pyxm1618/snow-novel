import { useState } from "react";
import {
  api,
  bookPath,
  catalogSchema,
  chapterName,
  operation,
  type Catalog,
} from "./api";
import { Dialog, Notice, useTask } from "./ui";
import type { Writer, Preferences } from "./Editor";

export function Settings({
  writer,
  value,
  change,
  close,
}: {
  writer: Writer;
  value: Preferences;
  change: (p: Preferences) => void;
  close: () => void;
}) {
  const editor = writer.editor;
  return (
    <Dialog title="排版与提醒" close={close}>
      <div className="stack">
        <div className="spread">
          <label>
            字号 {value.fontSize}
            <input
              type="range"
              min={16}
              max={30}
              value={value.fontSize}
              onChange={(e) =>
                change({ ...value, fontSize: Number(e.target.value) })
              }
            />
          </label>
          <label>
            行距 {value.spacing}
            <input
              type="range"
              min={1.5}
              max={3}
              step={0.05}
              value={value.spacing}
              onChange={(e) =>
                change({ ...value, spacing: Number(e.target.value) })
              }
            />
          </label>
        </div>
        <label>
          选中段落首行缩进
          <select
            defaultValue={editor.getAttributes("paragraph").indent}
            onChange={(e) =>
              editor.commands.updateAttributes("paragraph", {
                indent: Number(e.target.value),
              })
            }
          >
            {[0, 1, 2, 3, 4, 6, 8].map((n) => (
              <option key={n} value={n}>
                {n} 字
              </option>
            ))}
          </select>
        </label>
        <label>
          设定与逻辑提醒
          <select
            value={value.alerts}
            onChange={(e) =>
              change({
                ...value,
                alerts: e.target.value as Preferences["alerts"],
              })
            }
          >
            <option value="side">侧边显示</option>
            <option value="live">实时 · 及时刷新侧栏</option>
            <option value="delayed">延迟 · 停笔后再看</option>
            <option value="off">关闭</option>
          </select>
        </label>
        <label>
          <input
            type="checkbox"
            checked={value.personality}
            onChange={(e) =>
              change({ ...value, personality: e.target.checked })
            }
          />
          人物性格提醒
        </label>
        <small>写作提醒不影响完章审稿。错字和标点仅在审稿时集中查看。</small>
        <button className="primary" onClick={close}>
          完成
        </button>
      </div>
    </Dialog>
  );
}

export function Reorder({
  catalog,
  current,
  refresh,
  close,
}: {
  catalog: Catalog;
  current: string;
  refresh: () => Promise<Catalog>;
  close: () => void;
}) {
  const [id, setId] = useState(current);
  const original = catalog.chapters.findIndex((c) => c.id === id);
  const [volume, setVolume] = useState(
    catalog.chapters[original]?.volume_id ?? "",
  );
  const [position, setPosition] = useState(original + 1);
  const task = useTask();
  return (
    <Dialog title="调整章节顺序" close={close}>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          void task.run(async () => {
            const chapters = catalog.chapters.map(({ id, volume_id }) => ({
              id,
              volume_id,
            }));
            const [entry] = chapters.splice(original, 1);
            chapters.splice(position - 1, 0, {
              ...entry,
              volume_id: volume || null,
            });
            await api(
              bookPath(catalog.id) + "/catalog",
              catalogSchema,
              {
                operation_id: operation(),
                catalog_version: catalog.catalog_version,
                chapters,
                volumes: catalog.volumes,
              },
              "PUT",
            );
            await refresh();
            close();
          });
        }}
      >
        <label>
          要移动的章节
          <select
            value={id}
            onChange={(e) => {
              const next = catalog.chapters.findIndex(
                (c) => c.id === e.target.value,
              );
              setId(e.target.value);
              setPosition(next + 1);
              setVolume(catalog.chapters[next].volume_id ?? "");
            }}
          >
            {catalog.chapters.map((c) => (
              <option key={c.id} value={c.id}>
                {chapterName(catalog, c.id)} · {c.title}
              </option>
            ))}
          </select>
        </label>
        <label>
          移入
          <select value={volume} onChange={(e) => setVolume(e.target.value)}>
            <option value="">未分卷</option>
            {catalog.volumes.map((v) => (
              <option key={v.id} value={v.id}>
                {v.title}
              </option>
            ))}
          </select>
        </label>
        <label>
          全书新章序
          <input
            value={position}
            type="number"
            required
            min={1}
            max={catalog.chapters.length}
            onChange={(e) => setPosition(Number(e.target.value))}
          />
        </label>
        <Notice>{task.error}</Notice>
        <button className="primary" disabled={task.busy}>
          移动
        </button>
      </form>
    </Dialog>
  );
}
