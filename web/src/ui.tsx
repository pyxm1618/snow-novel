import { useEffect, useRef, useState, type ReactNode } from "react";
import { X } from "lucide-react";
import { errorText } from "./api";

export function useTask() {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  async function run(action: () => Promise<unknown>) {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
      lock.current = false;
    }
  }
  return { busy, run, error, setError };
}

export function Notice({ children }: { children?: ReactNode }) {
  return children ? (
    <p role="alert" className="notice">
      {children}
    </p>
  ) : null;
}
export function Dialog({
  title,
  children,
  close,
  wide = false,
  pending = false,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
  wide?: boolean;
  pending?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog
      ref={ref}
      className={wide ? "wide" : ""}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault();
        if (!pending) close();
      }}
    >
      <header className="spread">
        <h2>{title}</h2>
        <button aria-label="关闭" disabled={pending} onClick={close}>
          <X />
        </button>
      </header>
      {children}
    </dialog>
  );
}
export function FileText({
  read,
  label = "从 TXT 读取",
}: {
  read: (text: string) => void;
  label?: string;
}) {
  const task = useTask();
  const fileInput = useRef<HTMLInputElement>(null);
  const [fileName, setFileName] = useState("");
  return (
    <>
      <div className="fileText">
        <button
          type="button"
          className="green"
          disabled={task.busy}
          aria-label={label}
          onClick={() => fileInput.current?.click()}
        >
          从 TXT 读取
        </button>
        {fileName && <small aria-live="polite">{fileName}</small>}
        <input
          hidden
          ref={fileInput}
          type="file"
          accept=".txt,text/plain"
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (!file) return;
            e.target.value = "";
            setFileName("");
            void task.run(async () => {
              if (file.size > 1000000)
                throw new Error("材料过长，请分批整理至 20 万字以内");
              const content = new TextDecoder("utf-8", { fatal: true }).decode(
                await file.arrayBuffer(),
              );
              if (Array.from(content).length > 200000)
                throw new Error("材料超过 20 万字");
              read(content);
              setFileName(file.name);
            });
          }}
        />
      </div>
      <Notice>{task.error}</Notice>
    </>
  );
}
