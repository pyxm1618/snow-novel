import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import {
  api,
  bookPath,
  bookSchema,
  operation,
  type Catalog,
  type Profile,
} from "./api";
import { useTask } from "./ui";
import { profileForSave } from "./standards";

function useProfileEditor(catalog: Catalog) {
  const [profile, setProfile] = useState(catalog.profile);
  const [saved, setSaved] = useState({
    profile: catalog.profile,
    version: catalog.profile_version,
  });
  const [submitted, setSubmitted] = useState(false);
  const dirty = JSON.stringify(profile) !== JSON.stringify(saved.profile);
  const task = useTask();
  useEffect(() => {
    if (!dirty && !task.busy && catalog.profile_version > saved.version) {
      setProfile(catalog.profile);
      setSaved({ profile: catalog.profile, version: catalog.profile_version });
      setSubmitted(false);
    }
  }, [catalog.profile_version, saved.version, dirty, task.busy]);
  useEffect(() => {
    if (!dirty && !task.busy) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = true;
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty, task.busy]);
  function update(field: keyof Profile, value: string) {
    setProfile((current) => ({ ...current, [field]: value }));
  }
  function save(refresh: () => Promise<Catalog>) {
    return task.run(async () => {
      const submitted = profileForSave(saved.profile, profile);
      const receipt = await api(
        bookPath(catalog.id) + "/profile",
        bookSchema,
        {
          operation_id: operation(),
          base_version: saved.version,
          profile: submitted,
        },
        "PUT",
      );
      if (receipt.id !== catalog.id || receipt.profile_version <= saved.version)
        throw new Error("资料保存回执与当前作品或版本不符，请核查");
      setSaved({ profile: submitted, version: receipt.profile_version });
      if (submitted !== profile) {
        setProfile((current) =>
          current === profile
            ? submitted
            : { ...current, standards: submitted.standards },
        );
      }
      setSubmitted(true);
      await refresh();
    });
  }
  return {
    profile,
    update,
    dirty,
    save,
    task,
    success: submitted && !dirty,
    base: saved.version,
  };
}
const DraftContext = createContext<ReturnType<typeof useProfileEditor> | null>(
  null,
);
export function useProfileDraft() {
  const draft = useContext(DraftContext);
  if (!draft) throw new Error("未打开作品资料");
  return draft;
}
export function ProfileDraft({
  catalog,
  children,
}: {
  catalog: Catalog;
  children: ReactNode;
}) {
  const draft = useProfileEditor(catalog);
  return (
    <DraftContext.Provider value={draft}>{children}</DraftContext.Provider>
  );
}
