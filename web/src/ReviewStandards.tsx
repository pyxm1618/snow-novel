import { useState } from "react";
import type { Catalog } from "./api";
import {
  RuleText,
  ChangeList,
  intentLabels,
  intentOrigins,
} from "./StandardDetails";
import { StandardEditor } from "./StandardEditor";
import {
  editsFor,
  emptyDraft,
  names,
  removeRule,
  sources,
  type DraftRules,
  type Preview,
  type Standard,
} from "./standards";
import "./standards.css";

type Props = {
  catalog: Catalog;
  refresh: () => Promise<Catalog>;
  preview?: Preview;
  draft: DraftRules;
  change: (value: DraftRules) => void;
  invalidateApproval: () => void;
  focused: boolean;
};

export function ReviewStandards({
  catalog,
  refresh,
  preview,
  draft,
  change,
  invalidateApproval,
  focused,
}: Props) {
  const [editing, setEditing] = useState<Standard>();
  const [part, setPart] = useState<"effect" | "check">();
  const [pending, setPending] = useState("");
  const [newName, setNewName] = useState("");
  const selection = preview?.criteria ?? [];
  const applied =
    preview?.standards.filter((s) => s.source !== "default") ?? [];
  const proposed =
    preview?.suggestions.filter((s) => !selection.includes(s.dimension)) ?? [];
  const adjusted =
    draft.text !== undefined || draft.edits.length || draft.removals.length;
  function open(rule: Standard) {
    invalidateApproval();
    setEditing(rule);
  }
  function updateText(text: string) {
    const list = names(text);
    change({
      ...draft,
      text,
      edits: draft.edits.filter((s) => list.includes(s.dimension)),
      removals: [],
    });
  }
  function editPart(key: "effect" | "check", value?: string) {
    change({ ...draft, intent: { ...draft.intent, [key]: value } });
    setPart(undefined);
  }
  const value =
    draft.text ?? preview?.criteria.join("\n") ?? catalog.profile.criteria;
  return (
    <>
      {preview && !preview.intent.original && (
        <small>阅读效果和另需检查的问题暂未指定。可以直接审读。</small>
      )}
      {preview?.intent.original && (
        <section className="goalParts">
          <small>
            目标整理 · 原话来自
            {preview.intent.source === "book" ? "书级资料" : "本次输入"} ·
            资料版 {preview.profile_version}
          </small>
          {preview.intent.effective !== undefined &&
            preview.intent.effective !== preview.intent.original && (
              <small>
                本次生效 ·{" "}
                {preview.intent.effective || "已清空，不按原目标评价"}
              </small>
            )}
          {(["effect", "check"] as const).map((key) => {
            const row = preview.intent[key];
            return (
              <div key={key}>
                <div className="spread">
                  <b>{intentLabels[key]}</b>
                  <small>{intentOrigins[row.source]}</small>
                </div>
                {part === key ? (
                  <>
                    <textarea
                      maxLength={4000}
                      aria-label={intentLabels[key]}
                      value={pending}
                      onChange={(e) => setPending(e.target.value)}
                    />
                    <button
                      type="button"
                      onClick={() => editPart(key, pending.trim())}
                    >
                      确认修改
                    </button>
                    <button type="button" onClick={() => setPart(undefined)}>
                      取消
                    </button>
                  </>
                ) : (
                  <>
                    <p>
                      {row.text ||
                        (row.source === "removed"
                          ? "本次不另作说明"
                          : "尚无明确内容")}
                    </p>
                    {row.source === "suggested" && (
                      <button
                        type="button"
                        className="green"
                        onClick={() => editPart(key, row.text)}
                      >
                        采用
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => {
                        invalidateApproval();
                        setPart(key);
                        setPending(row.text);
                      }}
                    >
                      修改
                    </button>
                    {row.text && (
                      <button type="button" onClick={() => editPart(key, "")}>
                        移除
                      </button>
                    )}
                    {["author", "removed"].includes(row.source) && (
                      <button type="button" onClick={() => editPart(key)}>
                        恢复建议
                      </button>
                    )}
                  </>
                )}
              </div>
            );
          })}
        </section>
      )}
      {proposed.length > 0 && (
        <section className="recommendRules">
          <div className="spread">
            <h3>推荐标准</h3>
            <small>自主选择 · 默认不加入</small>
          </div>
          {proposed.map((item, index) => (
            <details key={item.dimension} open={index === 0}>
              <summary>
                {item.dimension}　<small>{item.reason}</small>
              </summary>
              <p>{item.question}</p>
              <button
                type="button"
                className="green"
                onClick={() => change(editsFor(draft, item))}
              >
                加入本次
              </button>
              <button type="button" onClick={() => open(item)}>
                调整后使用
              </button>
            </details>
          ))}
        </section>
      )}
      <label>
        评价标准 · 每行一项
        <textarea
          name="criteria"
          required={focused}
          value={value}
          onChange={(e) => updateText(e.target.value)}
          placeholder={
            focused ? "写下要检查的具体问题" : "可直接写下想请编辑核对的问题"
          }
        />
      </label>
      {adjusted ? (
        <div className="spread">
          <small>{value.trim() ? "本轮覆盖标准" : "本轮清空标准"}</small>
          <button
            type="button"
            onClick={() =>
              change({
                ...emptyDraft,
                person: draft.person,
                intent: draft.intent,
              })
            }
          >
            恢复书级标准
          </button>
        </div>
      ) : (
        <small>
          {draft.person ? "沿用全书和所选人物标准" : "沿用书级标准"}
          。编辑只影响本次，另行保存才会变更资料。
        </small>
      )}
      {preview && (
        <div className="rulesPanel">
          <ChangeList changes={preview.changes} />
          <details>
            <summary>逐项核对与保存 · {applied.length} 项自定标准</summary>
            <div className="row">
              <input
                aria-label="添加标准名称"
                value={newName}
                placeholder="写一个想检查的问题"
                maxLength={280}
                onChange={(e) => setNewName(e.target.value)}
              />
              <button
                type="button"
                disabled={!newName.trim() || selection.includes(newName.trim())}
                onClick={() => {
                  updateText([...names(value), newName.trim()].join("\n"));
                  setNewName("");
                }}
              >
                添加
              </button>
            </div>
            {applied.map((rule) => (
              <article key={rule.id}>
                <div className="spread">
                  <b>{rule.dimension}</b>
                  <small>
                    {sources[rule.source]} · 第 {rule.version} 版
                  </small>
                </div>
                <p>{rule.question}</p>
                <button
                  type="button"
                  className="green"
                  onClick={() => open(rule)}
                >
                  编辑与保存
                </button>
                <button
                  type="button"
                  onClick={() => change(removeRule(draft, rule.dimension))}
                >
                  本次移除
                </button>
                <details>
                  <summary>查看迹象和评分依据</summary>
                  <RuleText rule={rule} />
                </details>
              </article>
            ))}
            {preview.standards
              .filter((s) => s.source === "default")
              .map((rule) => (
                <details key={rule.id}>
                  <summary>{rule.dimension} · 综合审读</summary>
                  <RuleText rule={rule} />
                </details>
              ))}
          </details>
        </div>
      )}
      {editing && (
        <StandardEditor
          catalog={catalog}
          refresh={refresh}
          draft={draft}
          change={change}
          original={editing}
          close={() => setEditing(undefined)}
        />
      )}
    </>
  );
}
