import { useState } from "react";
import { createPortal } from "react-dom";
import { api, bookPath, bookSchema, operation, type Catalog } from "./api";
import { useProfileDraft } from "./profileDraft";
import { Dialog, Notice, useTask } from "./ui";
import {
  editsFor,
  identity,
  names,
  standard,
  type DraftRules,
  type PersonRef,
  type Standard,
} from "./standards";
import { RuleText } from "./StandardDetails";
type Props = {
  catalog: Catalog;
  refresh: () => Promise<Catalog>;
  draft: DraftRules;
  change: (v: DraftRules) => void;
  original: Standard;
  close: () => void;
};
const scoreKeys = ["6", "8", "10"] as const;
const fields = {
  question: "要核对的问题",
  positive_signs: "支持迹象",
  negative_signs: "相反迹象",
};

export function StandardEditor({
  catalog,
  refresh,
  draft,
  change,
  original,
  close,
}: Props) {
  const [base] = useState(catalog.profile_version);
  const [destination, setDestination] = useState("run");
  const [rule, setRule] = useState<Standard>(() => standard.parse(original));
  const author = useProfileDraft();
  const task = useTask();
  const person = destination === "character" ? draft.person : undefined;
  const profile = catalog.profile;
  const previous = (profile.standards ?? []).find(
    (s) =>
      s.dimension === rule.dimension && identity(s.person) === identity(person),
  );
  const valid =
    rule.dimension.trim() &&
    Object.keys(fields).every((k) => rule[k as keyof typeof fields].trim()) &&
    scoreKeys.every((k) => rule.anchors[k].trim());
  function submit(remove = false) {
    if (destination === "run") {
      change(editsFor(draft, rule));
      close();
      return;
    }
    void task.run(async () => {
      if (base !== catalog.profile_version)
        throw new Error("资料已变更，请关闭后重新核对。");
      if (author.dirty || author.task.busy)
        throw new Error("请先在大纲与目标中保存已有输入。");
      if (destination === "character" && !person)
        throw new Error("请先选择具体人物。");
      if (
        remove &&
        !window.confirm("仅移除所选范围保存的这条标准？历史审阅保持原样。")
      )
        return;
      const remaining = (profile.standards ?? []).filter((s) => s !== previous);
      if (!remove)
        remaining.push({
          ...standard.parse(rule),
          version: 1,
          person: person ?? null,
        });
      const criteria = person
        ? profile.criteria
        : remove
          ? names(profile.criteria)
              .filter((n) => n !== rule.dimension)
              .join("\n")
          : [...new Set([...names(profile.criteria), rule.dimension])].join(
              "\n",
            );
      const receipt = await api(
        bookPath(catalog.id) + "/profile",
        bookSchema,
        {
          operation_id: operation(),
          base_version: base,
          profile: { ...profile, criteria, standards: remaining },
        },
        "PUT",
      );
      if (receipt.id !== catalog.id || receipt.profile_version !== base + 1)
        throw new Error("标准版本回执异常，请刷新核对。");
      const latest = await refresh();
      if (latest.profile_version !== receipt.profile_version)
        throw new Error("资料再次变更，请核对最新版本。");
      change({
        ...draft,
        edits: draft.edits.filter((s) => s.dimension !== rule.dimension),
        removals: draft.removals.filter((s) => s !== rule.dimension),
        text:
          draft.text === undefined
            ? undefined
            : remove
              ? names(draft.text)
                  .filter((n) => n !== rule.dimension)
                  .join("\n")
              : [...new Set([...names(draft.text), rule.dimension])].join("\n"),
      });
      close();
    });
  }
  const saved =
    !!previous || (!person && names(profile.criteria).includes(rule.dimension));
  return createPortal(
    <Dialog title="调整标准" close={close} pending={task.busy}>
      <form
        className="stack standardEdit"
        onSubmit={(event) => {
          event.preventDefault();
          event.stopPropagation();
          submit();
        }}
      >
        <label>
          作用范围
          <select
            aria-label="标准作用范围"
            value={destination}
            onChange={(e) => setDestination(e.target.value)}
          >
            <option value="run">仅本次</option>
            <option value="book">保存为全书标准</option>
            {draft.person && (
              <option value="character">
                仅人物 · {draft.person.name}（{draft.person.label}）
              </option>
            )}
          </select>
        </label>
        <label>
          标准名称
          <input required readOnly maxLength={280} value={rule.dimension} />
        </label>
        {Object.entries(fields).map(([key, label]) => (
          <label key={key}>
            {label}
            <textarea
              required
              rows={2}
              maxLength={2000}
              value={rule[key as keyof typeof fields]}
              onChange={(e) => setRule({ ...rule, [key]: e.target.value })}
            />
          </label>
        ))}
        {scoreKeys.map((k) => (
          <label key={k}>
            {k} 分依据
            <textarea
              required
              rows={2}
              maxLength={2000}
              value={rule.anchors[k]}
              onChange={(e) =>
                setRule({
                  ...rule,
                  anchors: { ...rule.anchors, [k]: e.target.value },
                })
              }
            />
          </label>
        ))}
        {destination !== "run" && (
          <small>
            保存将生成新的作者资料版本。旧报告保留，新审阅需重新确认授权。
          </small>
        )}
        {previous && destination !== "run" && (
          <details>
            <summary>已存内容 · 第 {previous.version} 版</summary>
            <RuleText rule={previous} />
          </details>
        )}
        <Notice>{task.error}</Notice>
        <div className="spread">
          <button className="primary" disabled={!valid || task.busy}>
            {destination === "run"
              ? "用于本次"
              : destination === "book"
                ? "保存全书标准"
                : "保存人物标准"}
          </button>
          {destination !== "run" && saved && (
            <button
              type="button"
              disabled={task.busy}
              onClick={() => submit(true)}
            >
              移除已存标准
            </button>
          )}
        </div>
      </form>
    </Dialog>,
    document.body,
  );
}

export function SelectPerson({
  subject,
  selected,
  people,
  choose,
}: {
  subject: string;
  selected?: PersonRef;
  people: PersonRef[];
  choose: (p?: PersonRef) => void;
}) {
  const [label, setLabel] = useState("");
  const list =
    selected && !people.some((p) => identity(p) === identity(selected))
      ? [selected, ...people]
      : people;
  return (
    <div className="personStandard">
      <label>
        人物身份
        <select
          aria-label="人物身份"
          value={identity(selected)}
          onChange={(e) =>
            choose(list.find((p) => identity(p) === e.target.value))
          }
        >
          <option value="">只用姓名查找，不套用人物标准</option>
          {list.map((p) => (
            <option key={identity(p)} value={identity(p)}>
              {p.name} · {p.label} · {p.kind === "author" ? "作者指定" : "档案"}{" "}
              {p.id.slice(0, 6)}
            </option>
          ))}
        </select>
      </label>
      <details>
        <summary>指定另一位同名人物</summary>
        <label>
          人物区分说明
          <input
            maxLength={120}
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            placeholder="如北城的掌柜"
          />
        </label>
        <button
          className="green"
          type="button"
          disabled={!label.trim()}
          onClick={(e) => {
            choose({
              kind: "author",
              id: operation(),
              name: subject.trim(),
              label: label.trim(),
            });
            setLabel("");
            e.currentTarget.closest("details")?.removeAttribute("open");
          }}
        >
          指定此人
        </button>
        <small>仅用于区分人物标准，保存后可再次选择。</small>
      </details>
    </div>
  );
}
