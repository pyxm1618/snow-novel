import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { z } from "zod";
import { api, bookPath, chapterName, errorText, operation } from "./api";
import { identityFlags, recordSchema, versionSchema } from "./memory";
import type { MaterialsProps } from "./Materials";
import { cite } from "./text";
import { Quotes } from "./Report";
import { Notice, useTask } from "./ui";

const answer = versionSchema.extend({
  status: z.enum(["complete", "partial"]),
  answer: z.string(),
  results: recordSchema.array(),
  gaps: z.string().array(),
});
const identities = versionSchema.extend({
  people: z.array(
    z.object({
      ...identityFlags,
      id: z.uuid(),
      name: z.string().min(1),
      aliases: z.string().array(),
      chapter_id: z.uuid().nullish(),
    }),
  ),
});
const matches = versionSchema.extend({
  results: recordSchema.array(),
  gaps: z.string().array(),
  total: z.int().nonnegative(),
  next_page: z.int().positive().nullable(),
});
const response = z.union([
  answer,
  versionSchema.extend({
    job_id: z.uuid(),
    status: z.enum(["queued", "running"]),
  }),
]);

export function Questions({
  catalog,
  memory,
  chapterId,
  selection,
  query,
  jump,
  chapter,
}: MaterialsProps & { query: string }) {
  const path = bookPath(catalog.id) + "/memory";
  const task = useTask();
  const controller = useRef<AbortController | null>(null);
  const [result, setResult] = useState<
    z.infer<typeof answer> | z.infer<typeof matches>
  >();
  const [progress, setProgress] = useState("");
  const [job, setJob] = useState<string>();
  const [limit, setLimit] = useState(false);
  const [through, setThrough] = useState(chapterId);
  const [order, setOrder] = useState("");
  const [selected, setSelected] = useState<{ key: string; id: string }>();
  const [choices, setChoices] = useState<{
    key: string;
    people: z.infer<typeof identities>["people"];
  }>();
  const [failure, setFailure] = useState("");
  const [retry, setRetry] = useState(0);
  const end = limit ? selection?.end : undefined;
  const range = {
    through: end ? chapterId : through,
    paragraph_id: end?.paragraph_id,
    offset: end?.offset,
    story_order: order ? Number(order) : undefined,
  };
  const params = new URLSearchParams({
    revision: String(catalog.revision),
    memory_version: String(catalog.memory_version),
  });
  for (const [k, v] of Object.entries(range))
    if (v !== undefined) params.set(k, String(v));
  const key = path + "/people?" + params;
  const people = choices?.key === key ? choices.people : undefined;
  const owner = !selected
    ? ""
    : selected.key === key &&
        people?.some((p) => p.id === selected.id && !p.ambiguous)
      ? selected.id
      : "reselect";
  const blocked = !memory || task.busy || !!job || owner === "reselect";
  useEffect(() => {
    const abort = new AbortController();
    setFailure("");
    setChoices(undefined);
    if (!memory) return;
    void api(key, identities, undefined, "GET", abort.signal)
      .then((result) => {
        if (abort.signal.aborted) return;
        if (
          result.revision !== catalog.revision ||
          result.memory_version !== catalog.memory_version
        )
          throw new Error("当前版本已变化，请重查");
        setChoices({ key, people: result.people });
      })
      .catch((e) => {
        if (!abort.signal.aborted) setFailure(errorText(e));
      });
    return () => abort.abort();
  }, [key, !!memory, retry]);
  useLayoutEffect(() => {
    if (owner === "reselect" && selected?.key !== key)
      setSelected({ key, id: "" });
    setResult(undefined);
    setProgress("");
    setJob(undefined);
    task.setError("");
    return () => controller.current?.abort();
  }, [key, owner]);
  function run(fields?: FormData, page?: number) {
    void task.run(async () => {
      const abort = new AbortController();
      controller.current = abort;
      const { signal } = abort;
      setProgress("提交查证中");
      setResult(undefined);
      try {
        let route = path + "/ask";
        let body: object | undefined;
        if (fields) {
          if (owner === "reselect")
            throw new Error("请按当前截止点重新选择视角");
          if (end && selection)
            cite(chapter, chapter.id, chapter.version, selection);
          const scope = { ...range, person_id: owner || undefined };
          if (page) {
            const found = await api(
              path + "/search",
              matches,
              { ...scope, q: fields.get("question"), page },
              "POST",
              signal,
            );
            signal.throwIfAborted();
            if (
              found.revision !== catalog.revision ||
              found.memory_version !== catalog.memory_version
            )
              throw new Error("正文或资料已变化，请重新查证");
            setResult(found);
            setProgress("");
            return;
          }
          body = {
            operation_id: operation(),
            base_version: catalog.memory_version,
            revision: catalog.revision,
            question: fields.get("question"),
            ...scope,
            allow_model: fields.has("allow_model"),
            max_tokens: 200000,
          };
        } else if (job) route += "/" + job;
        else throw new Error("未找到正在查证的任务");
        while (!signal.aborted) {
          const next = await api(
            route,
            response,
            body,
            body ? "POST" : "GET",
            signal,
          );
          signal.throwIfAborted();
          if (
            next.revision !== catalog.revision ||
            next.memory_version !== catalog.memory_version
          )
            throw new Error("正文或资料已变化，请重新查证");
          if (!("job_id" in next)) {
            setResult(next);
            setProgress("");
            setJob(undefined);
            return;
          }
          setJob(next.job_id);
          setProgress(next.status === "queued" ? "查证已排队" : "正在回查原文");
          route = path + "/ask/" + next.job_id;
          body = undefined;
          await new Promise((resolve) => setTimeout(resolve, 1600));
        }
      } catch (e) {
        if (!signal.aborted) {
          setProgress("");
          throw e;
        }
      }
    });
  }
  return (
    <div className="columns materials">
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          const fields = new FormData(e.currentTarget);
          e.currentTarget.querySelector<HTMLInputElement>(
            "[name=allow_model]",
          )!.checked = false;
          const submitter = (e.nativeEvent as SubmitEvent).submitter;
          run(fields, Number(submitter?.getAttribute("value")) || undefined);
        }}
      >
        <label>
          想查证什么？
          <textarea
            name="question"
            onChange={(event) => {
              event.currentTarget.form!.querySelector<HTMLInputElement>(
                "[name=allow_model]",
              )!.checked = false;
              controller.current?.abort();
              setJob(undefined);
              setProgress("");
              setResult(undefined);
              task.setError("");
            }}
            maxLength={2000}
            rows={4}
            required
            defaultValue={query}
          />
        </label>
        <label>
          截至
          <select
            name="through"
            value={through}
            onChange={(e) => setThrough(e.target.value)}
            disabled={limit}
          >
            {catalog.chapters.map((c) => (
              <option key={c.id} value={c.id}>
                {chapterName(catalog, c.id)}
              </option>
            ))}
          </select>
        </label>
        {selection && (
          <label>
            <input
              type="checkbox"
              checked={limit}
              onChange={(e) => setLimit(e.target.checked)}
            />
            改为截至本章选段末尾
          </label>
        )}
        {selection && limit && <blockquote>{selection.text}</blockquote>}
        <label>
          视角
          <select
            value={owner}
            onChange={(e) =>
              setSelected(
                e.target.value ? { key, id: e.target.value } : undefined,
              )
            }
          >
            {owner === "reselect" && (
              <option value="reselect" disabled>
                截止点已变，请重新选择
              </option>
            )}
            <option value="">已写正文</option>
            {people?.map((p) => (
              <option key={p.id} value={p.id} disabled={p.ambiguous}>
                {p.name}
                {p.ambiguous ? " · 身份待核" : ""}
                {p.aliases.length ? " · " + p.aliases.join("、") : ""}
                {p.chapter_id ? " · " + chapterName(catalog, p.chapter_id) : ""}
              </option>
            ))}
          </select>
        </label>
        {people
          ?.filter((p) => p.ambiguous)
          .map((p) => (
            <Notice key={p.id}>
              {p.name}的身份待核
              {p.candidates?.length
                ? "，可能指" + p.candidates.map((c) => c.name).join("、")
                : ""}
              。可先查已写正文，不能合并为同一人物查证。
            </Notice>
          ))}
        {failure ? (
          <Notice>
            人物视角暂不可用 · {failure}
            <button type="button" onClick={() => setRetry(retry + 1)}>
              重试
            </button>
          </Notice>
        ) : !people ? (
          <small>正在核对截止点内的人物…</small>
        ) : (
          people.length === 0 && <small>此范围没有可定位的人物。</small>
        )}
        <label>
          故事顺序截止点（可选）
          <input
            type="number"
            min={0}
            max={2147483647}
            name="order"
            value={order}
            onChange={(e) => setOrder(e.target.value)}
          />
        </label>
        <button value="1" disabled={blocked}>
          只查原文与证据
        </button>
        {result && "next_page" in result && result.next_page && (
          <button value={result.next_page} disabled={blocked}>
            下一页证据
          </button>
        )}
        <label>
          <input
            key={
              key +
              owner +
              ":" +
              catalog.profile_version +
              ":" +
              catalog.catalog_version
            }
            type="checkbox"
            name="allow_model"
          />
          允许本次向服务端配置的模型发送问题与可查材料，累计不超过 20 万
          Token，可能产生费用。
        </label>
        <button className="primary" disabled={blocked}>
          查证
        </button>
      </form>
      <section>
        <h3>查证结果</h3>
        <Notice>{task.error}</Notice>
        {progress && <p>{progress}</p>}
        {job &&
          (task.busy ? (
            <button
              onClick={() => {
                controller.current?.abort();
                setProgress("已停止查看，后台任务可能仍在执行。");
              }}
            >
              停止查看
            </button>
          ) : (
            <button onClick={() => run()}>继续查看</button>
          ))}
        {result &&
          memory &&
          result.revision === catalog.revision &&
          result.memory_version === catalog.memory_version && (
            <>
              {"answer" in result ? (
                <>
                  {result.status === "partial" && (
                    <Notice>仅部分材料已核查</Notice>
                  )}
                  <p>{result.answer}</p>
                </>
              ) : (
                <p>共 {result.total} 条证据 · 未调用模型</p>
              )}
              {result.results.map((hit) => (
                <article key={hit.id}>
                  <p>{hit.summary}</p>
                  <Quotes
                    catalog={catalog}
                    jump={(e) => jump(e, true)}
                    items={hit.evidence}
                  />
                  {hit.counter?.length ? (
                    <>
                      <h4>反证</h4>
                      <Quotes
                        catalog={catalog}
                        jump={(e) => jump(e, true)}
                        items={hit.counter}
                      />
                    </>
                  ) : null}
                </article>
              ))}
              {result.gaps.map((gap, i) => (
                <Notice key={i}>{gap}</Notice>
              ))}
            </>
          )}
      </section>
    </div>
  );
}
