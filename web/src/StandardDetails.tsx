import { scopes, routes } from "./review";
import {
  sources,
  type Standard,
  type Effective,
  type StandardChange,
  type Intent,
} from "./standards";

const fields = {
  question: "要核对的问题",
  positive_signs: "支持迹象",
  negative_signs: "相反迹象",
};
const scores = ["6", "8", "10"] as const;
export const intentLabels = {
  effect: "希望的阅读效果",
  check: "另外想检查的问题",
};
export const intentOrigins = {
  suggested: "整理建议",
  author: "作者确认",
  removed: "本次已移除",
  unknown: "未知",
};
export function RuleText({ rule }: { rule: Standard }) {
  return (
    <div className="ruleText">
      {Object.entries(fields).map(([k, label]) => (
        <p key={k}>
          <b>{label}</b>
          {rule[k as keyof typeof fields]}
        </p>
      ))}
      {scores.map((n) => (
        <p key={n}>
          <b>{n} 分</b>
          {rule.anchors[n]}
        </p>
      ))}
    </div>
  );
}
export function ChangeList({ changes }: { changes?: StandardChange[] }) {
  if (!changes?.length) return null;
  return (
    <div className="standardChanges">
      {changes.map(({ dimension, before, after }, i) => {
        const diff =
          before && after
            ? [
                ...Object.entries(fields).map(([key, label]) => ({
                  label,
                  before: before[key as keyof typeof fields],
                  after: after[key as keyof typeof fields],
                })),
                ...scores.map((n) => ({
                  label: n + " 分",
                  before: before.anchors[n],
                  after: after.anchors[n],
                })),
              ].filter((d) => d.before !== d.after)
            : [];
        return (
          <div key={i}>
            <strong>{dimension}</strong>　
            {before && after
              ? sources[before.source] + " → " + sources[after.source]
              : before
                ? "本次移除"
                : "本次新增"}
            {diff.map((change) => (
              <p key={change.label}>
                <small>{change.label}</small>　<del>{change.before}</del> →{" "}
                {change.after}
              </p>
            ))}
            {!diff.length && <p>{(after ?? before)?.question}</p>}
          </div>
        );
      })}
    </div>
  );
}
export function FrozenRules({
  rules,
  intent,
  changes,
}: {
  rules?: Effective[];
  intent?: Intent | null;
  changes?: StandardChange[];
}) {
  return (
    <>
      {intent &&
        Object.entries(intentLabels).map(([key, label]) => {
          const field = intent[key as keyof typeof intentLabels];
          return (
            <p key={key}>
              <b>{label}</b> · {intentOrigins[field.source]}　{field.text}
            </p>
          );
        })}
      <ChangeList changes={changes} />
      {rules?.map((rule) => (
        <details key={rule.id}>
          <summary>
            {rule.dimension} · {sources[rule.source]} · 第 {rule.version} 版
          </summary>
          <small>
            {routes[rule.route]} · {scopes[rule.scope as keyof typeof scopes]} ·{" "}
            {rule.applies_to}
            {rule.chapter_type && " · " + rule.chapter_type}
          </small>
          <RuleText rule={rule} />
        </details>
      ))}
    </>
  );
}
