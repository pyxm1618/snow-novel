import { useEffect, useRef, useState } from "react";
import { api, bookPath, errorText, HttpError, type Catalog } from "./api";
import {
  names,
  previewSchema,
  type DraftRules,
  type Preview,
} from "./standards";

export function useStandards(
  catalog: Catalog,
  scope: string,
  mode: string,
  subject: string,
  chapterType: string,
  goal: string | undefined,
  draft: DraftRules,
  refresh: () => Promise<Catalog>,
) {
  const read = useRef(refresh);
  read.current = refresh;
  const [result, setResult] = useState<{
    key: string;
    value?: Preview;
    error?: string;
  }>();
  const [retry, setRetry] = useState(0);
  const fields = {
    ...(draft.text !== undefined ? { criteria: names(draft.text) } : {}),
    ...(goal !== undefined ? { goal: goal.trim() } : {}),
    chapter_type: chapterType,
    standard_options: {
      profile_version: catalog.profile_version,
      person: draft.person,
      edits: draft.edits,
      removals: draft.removals,
      intent: draft.intent,
    },
  };
  const request = JSON.stringify({
    ...fields,
    scope,
    mode,
    subject: ["character", "storyline"].includes(scope) ? subject : "",
    revision: catalog.revision,
    memory_version: catalog.memory_version,
  });
  const key = catalog.id + request;
  useEffect(() => {
    if (mode === "reader") return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      api(
        bookPath(catalog.id) + "/reviews/standards-preview",
        previewSchema,
        JSON.parse(request),
        "POST",
        controller.signal,
      )
        .catch(async (error) => {
          if (
            !controller.signal.aborted &&
            error instanceof HttpError &&
            error.reselect
          )
            await read.current();
          throw error;
        })
        .then((value) => {
          if (controller.signal.aborted) return;
          if (value.profile_version !== catalog.profile_version)
            throw new Error("资料版本已变更，请重新核对。");
          setResult({ key, value });
        })
        .catch((e) => {
          if (!controller.signal.aborted)
            setResult({ key, error: errorText(e) });
        });
    }, 130);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [key, mode, request, catalog.id, catalog.profile_version, retry]);
  const current = result?.key === key ? result : undefined;
  return {
    fields,
    preview: current?.value,
    loading: mode !== "reader" && !current,
    error: current?.error,
    retry: async () => {
      try {
        await read.current();
        setResult(undefined);
        setRetry((i) => i + 1);
      } catch (error) {
        setResult({ key, error: errorText(error) });
      }
    },
  };
}
