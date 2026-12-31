import { useLayoutEffect, useRef, useState } from "react";
import { SelectPerson } from "./StandardEditor";
import { ReviewStandards } from "./ReviewStandards";
import { emptyDraft, type DraftRules } from "./standards";
import { useStandards } from "./useStandards";
import { Notice } from "./ui";
import { chapterName, type Catalog, type Chapter } from "./api";
import { scopes, type ReviewStart, type Send } from "./review";
import type { Selection } from "./text";

export const defaultTokenLimit = "200000";
type Budget = { tokenLimit: string; setTokenLimit: (value: string) => void };
export function Grant({
  verify = false,
  awaitingRules = false,
  budget,
  catalog,
  purpose,
}: {
  verify?: boolean;
  awaitingRules?: boolean;
  budget?: Budget;
  catalog: Catalog;
  purpose: string;
}) {
  return (
    <fieldset className="stack grant">
      <legend>本次外发与用量</legend>
      <small>
        {purpose} · 书稿版 {catalog.revision} · 整理版 {catalog.memory_version}
      </small>
      <label>
        <input type="checkbox" name="allow_model" disabled={awaitingRules} />{" "}
        允许本次将选中原文、查证范围、目标与标准、补充材料及异议交由服务端配置的
        DeepSeek 处理，可能产生费用。
      </label>
      {verify && (
        <label>
          <input type="checkbox" name="allow_pro" /> 允许改用 Pro 复核
        </label>
      )}
      <label>
        累计输入输出上限（Token）
        <input
          type="number"
          required
          min={1}
          name="max_tokens"
          {...(budget
            ? {
                value: budget.tokenLimit,
                onChange: (event: React.ChangeEvent<HTMLInputElement>) =>
                  budget.setTokenLimit(event.target.value),
              }
            : { defaultValue: defaultTokenLimit })}
        />
      </label>
      <small>上限不代表费用。未勾选或服务端未启用时不会外发。</small>
    </fieldset>
  );
}
export function clearGrants(target: ParentNode) {
  for (const box of target.querySelectorAll<HTMLInputElement>(
    "input[name=allow_model],input[name=allow_pro]",
  ))
    box.checked = false;
}
export function grant(form: HTMLFormElement) {
  const fields = new FormData(form);
  clearGrants(form);

  return {
    allow_model: fields.has("allow_model"),
    max_tokens: Number(fields.get("max_tokens")),
    ...(fields.has("allow_model") && fields.has("allow_pro")
      ? { allow_pro: true }
      : {}),
  };
}
export const profiles: Record<string, string> = {
  general: "综合读者",
  plot: "情节读者",
  emotion: "情感读者",
  mystery: "悬疑读者",
};
export function ReviewForm({
  catalog,
  chapter,
  start,
  invalidateApproval,
  refresh,
  tokenLimit,
  setTokenLimit,
  send,
  busy,
  selection,
}: {
  catalog: Catalog;
  chapter?: Chapter;
  start?: ReviewStart;
  invalidateApproval: () => void;
  refresh: () => Promise<Catalog>;
  send: Send;
  busy: boolean;
  selection?: Selection;
} & Budget) {
  const [scope, setScope] = useState(
    start?.scope ?? (chapter ? "chapter" : "outline"),
  );
  const [mode, setMode] = useState("full");
  const reader = mode === "reader";
  const recommendContext = (scope: string) =>
    ["character", "storyline"].includes(scope)
      ? "book"
      : scope === "chapter"
        ? "prefix"
        : "target";
  const [context, setContext] = useState(recommendContext(scope));
  const selected = start?.selection ?? selection;
  const [first, setFirst] = useState(chapter?.id ?? "");
  const [last, setLast] = useState(chapter?.id ?? "");
  const [limit, setLimit] = useState(false);
  const [subject, setSubject] = useState(start?.subject ?? "");
  const profile = catalog.profile;
  const [goal, setGoal] = useState<string>();
  const [chapterType, setChapterType] = useState("");
  const [draft, setDraft] = useState<DraftRules>({
    ...emptyDraft,
    person: start?.person,
  });
  const previousBookGoal = useRef(profile.goal);
  useLayoutEffect(() => {
    if (goal === undefined && previousBookGoal.current !== profile.goal)
      setDraft((current) => ({ ...current, intent: undefined }));
    previousBookGoal.current = profile.goal;
  }, [goal, profile.goal]);
  const {
    fields: reviewFields,
    preview,
    error,
    loading,
    retry,
  } = useStandards(
    catalog,
    scope,
    mode,
    subject,
    chapterType,
    goal,
    draft,
    refresh,
  );
  const awaitingRules = !reader && !preview;
  function selectSubject(value: string) {
    setSubject(value);
    setDraft(emptyDraft);
  }
  // Programmatic resets change the effective request without an input event.
  useLayoutEffect(invalidateApproval, [
    invalidateApproval,
    scope,
    mode,
    context,
    first,
    last,
    limit,
    subject,
    goal,
    draft,
    chapterType,
  ]);
  const audience = profile.audience + profile.genre;
  const recommend = /推理|悬疑/.test(audience)
    ? "mystery"
    : /言情|情感/.test(audience)
      ? "emotion"
      : /剧情|情节/.test(audience)
        ? "plot"
        : "general";
  const basis =
    scope === "range" ? catalog.chapters.find((c) => c.id === first)! : chapter;
  return (
    <form
      className="stack reviewBrief"
      onSubmit={(e) => {
        e.preventDefault();
        const fields = new FormData(e.currentTarget);
        if (awaitingRules) return;
        send("", {
          ...grant(e.currentTarget),
          scope,
          context,
          mode,
          ...(basis && ["chapter", "selection", "range"].includes(scope)
            ? { chapter_id: basis.id, version: basis.version }
            : {}),
          ...(scope === "selection" && selected
            ? { start: selected.start, end: selected.end }
            : {}),
          ...(scope === "chapter" && limit && selected
            ? { end: selected.end }
            : {}),
          ...(scope === "range" ? { end_chapter_id: last } : {}),
          ...(scope === "volume" ? { volume_id: fields.get("volume") } : {}),
          ...(["character", "storyline"].includes(scope) ? { subject } : {}),
          ...(reader
            ? { reader_profile: fields.get("reader_profile") }
            : reviewFields),
        });
      }}
    >
      <label>
        审读对象
        <select
          value={scope}
          onChange={(e) => {
            const value = e.target.value as typeof scope;
            if (scope === "character" || value === "character")
              selectSubject("");
            setScope(value);
            setContext(recommendContext(value));
            if (!["chapter", "selection"].includes(value) && reader)
              setMode("full");
          }}
        >
          {Object.entries(scopes).map(([key, label]) => (
            <option
              value={key}
              key={key}
              disabled={
                (!chapter && key !== "outline") ||
                (key === "selection" && !selected) ||
                (key === "volume" && !catalog.volumes.length)
              }
            >
              {label}
            </option>
          ))}
        </select>
      </label>
      {scope === "selection" && <blockquote>{selected?.text}</blockquote>}
      {scope === "chapter" && selected && (
        <label>
          <input
            type="checkbox"
            checked={limit}
            onChange={(e) => setLimit(e.target.checked)}
          />
          只读到当前选段末尾
        </label>
      )}
      {scope === "range" && (
        <div className="columns">
          {[first, last].map((id, i) => (
            <label key={i}>
              {i ? "末章" : "首章"}
              <select
                value={id}
                onChange={(e) =>
                  i ? setLast(e.target.value) : setFirst(e.target.value)
                }
              >
                {catalog.chapters.map((c) => (
                  <option value={c.id} key={c.id}>
                    {chapterName(catalog, c.id)} · {c.title}
                  </option>
                ))}
              </select>
            </label>
          ))}
        </div>
      )}
      {scope === "volume" && (
        <label>
          选卷
          <select
            key={catalog.catalog_version}
            required
            name="volume"
            defaultValue={chapter?.volume_id ?? ""}
          >
            {!chapter?.volume_id && (
              <option value="" disabled>
                当前章未分卷，请选择要审阅的卷
              </option>
            )}
            {catalog.volumes.map((v) => (
              <option key={v.id} value={v.id}>
                {v.title}
              </option>
            ))}
          </select>
        </label>
      )}
      {["character", "storyline"].includes(scope) && (
        <label>
          {scope === "character" ? "人物名" : "故事线名称"}
          <input
            required
            value={subject}
            onChange={(e) => selectSubject(e.target.value)}
          />
        </label>
      )}
      {scope === "character" && subject.trim() && (
        <SelectPerson
          subject={subject}
          selected={draft.person}
          people={preview?.people ?? []}
          choose={(person) =>
            setDraft({ ...emptyDraft, person, intent: draft.intent })
          }
        />
      )}
      <label>
        审读方式
        <select
          value={mode}
          onChange={(e) => {
            setMode(e.target.value);
            if (e.target.value === "reader") setContext("target");
          }}
        >
          <option value="full">双编辑综合审读与自由审稿</option>
          <option value="focused">只看自定标准</option>
          {["chapter", "selection"].includes(scope) && (
            <option value="reader">模拟读者</option>
          )}
        </select>
      </label>
      <label>
        可查资料
        <select
          disabled={!chapter}
          value={context}
          onChange={(e) => setContext(e.target.value)}
        >
          <option value="target">只看所选范围</option>
          <option value="prefix">可查截至此处的前文</option>
          {!reader && <option value="book">可回查全书</option>}
        </select>
      </label>
      {reader ? (
        <>
          <label>
            阅读偏好
            <select name="reader_profile" defaultValue={recommend}>
              {Object.entries(profiles).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                  {key === recommend ? " · 推荐" : ""}
                </option>
              ))}
            </select>
          </label>
          <small>
            只读截至所选位置的正文，读完再对照创作意图。模拟体验不代表真实读者。
          </small>
        </>
      ) : (
        <>
          <label>
            章型
            <input
              name="chapter_type"
              maxLength={200}
              value={chapterType}
              onChange={(e) => setChapterType(e.target.value)}
              placeholder="如铺垫、转折或收束"
            />
          </label>
          <label>
            本次创作目标
            <textarea
              name="goal"
              maxLength={4000}
              value={goal ?? profile.goal}
              onChange={(e) => {
                setGoal(e.target.value);
                setDraft({ ...draft, intent: undefined });
              }}
            />
          </label>
          {goal === undefined ? (
            <small>沿用书级目标。修改仅对本轮生效。</small>
          ) : (
            <div className="spread">
              <small>{goal.trim() ? "本轮覆盖目标" : "本轮清空目标"}</small>
              <button
                type="button"
                onClick={() => {
                  setGoal(undefined);
                  setDraft({ ...draft, intent: undefined });
                }}
              >
                恢复书级目标
              </button>
            </div>
          )}
          <ReviewStandards
            catalog={catalog}
            refresh={refresh}
            draft={draft}
            preview={preview}
            focused={mode === "focused"}
            change={setDraft}
            invalidateApproval={invalidateApproval}
          />
          {loading && <small>正在核对本次标准…</small>}
          {error && (
            <Notice>
              {error}
              <button
                type="button"
                onClick={() => {
                  void retry();
                }}
              >
                重新核对
              </button>
            </Notice>
          )}
          <small>
            {[profile.genre, profile.platform, profile.audience]
              .filter(Boolean)
              .join(" · ") || "可在大纲与目标中补充题材、读者与连载平台。"}
          </small>
        </>
      )}
      <Grant
        catalog={catalog}
        awaitingRules={awaitingRules}
        purpose={
          reader ? "模拟阅读" : mode === "focused" ? "专项审阅" : "综合审阅"
        }
        budget={{ tokenLimit, setTokenLimit }}
      />
      <button disabled={busy || awaitingRules} className="primary">
        {reader ? "开始模拟阅读" : "发起审稿"}
      </button>
    </form>
  );
}
