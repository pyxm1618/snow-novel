import { lazy, Suspense, useEffect, useState, useRef } from "react";
import { createRoot } from "react-dom/client";
import { ArrowUpRight, BookOpen, Feather, Import, Plus } from "lucide-react";
import {
  api,
  bookPath,
  bookSchema,
  catalogSchema,
  HttpError,
  okSchema,
  saveText,
  setOwner,
  userSchema,
  type Catalog,
  type User,
} from "./api";
import { listDrafts, forgetDraft, type Draft } from "./drafts";
import { Dialog, Notice, useTask } from "./ui";
const Desk = lazy(async () => ({ default: (await import("./Desk")).Desk }));
import "./style.css";

function App() {
  const [user, setUser] = useState<User | null>();
  const task = useTask();
  const [locked, setLocked] = useState(false);
  const channel =
    typeof BroadcastChannel === "undefined" ? undefined : "snow-account";
  function login(account: User | null, announce = true) {
    if (announce && channel) {
      const changes = new BroadcastChannel(channel);
      changes.postMessage("changed");
      changes.close();
    }
    setLocked(false);
    setOwner(account?.id);
    setUser(account);
  }
  function check() {
    void task.run(async () => {
      try {
        login(await api("/auth/me", userSchema), false);
      } catch (error) {
        if (error instanceof HttpError && error.status === 401)
          login(null, false);
        else throw error;
      }
    });
  }
  useEffect(check, []);
  const validation = useRef(0);
  async function confirmOwner() {
    const ticket = ++validation.current;
    try {
      const account = await api("/auth/me", userSchema);
      if (ticket === validation.current) setLocked(account.id !== user?.id);
    } catch (e) {
      if (e instanceof HttpError && e.status === 401) setLocked(true);
      else throw e;
    }
  }
  useEffect(() => {
    if (!user) return;
    const changes = channel ? new BroadcastChannel(channel) : undefined;
    const lock = () => {
      validation.current++;
      setLocked(true);
    };
    const verify = () => void task.run(confirmOwner);
    if (changes)
      changes.onmessage = () => {
        lock();
        verify();
      };
    window.addEventListener("focus", verify);
    window.addEventListener("snow-session-ended", lock);
    return () => {
      changes?.close();
      window.removeEventListener("focus", verify);
      window.removeEventListener("snow-session-ended", lock);
    };
  }, [user]);
  if (user === undefined)
    return (
      <main className="center">
        {task.error ? (
          <div>
            <Notice>{task.error}</Notice>
            <button onClick={check}>重新连接</button>
          </div>
        ) : (
          "正在打开书架…"
        )}
      </main>
    );
  if (!user) return <SignIn login={login} />;
  return (
    <>
      <div hidden={locked} inert={locked} className="sessionPage">
        <Shelf
          user={user}
          logout={async () => {
            try {
              await api("/auth/logout", okSchema, {});
              login(null);
            } catch (error) {
              if (error instanceof HttpError && error.status === 401)
                login(null);
              else throw error;
            }
          }}
        />
      </div>
      {locked && (
        <Dialog title="工作台已锁定" close={() => setLocked(true)} pending>
          <div className="stack">
            <p>
              浏览器登录状态已变化。当前输入保留在此标签页，请在其他标签页重新登录原账号，再验证身份。
            </p>
            <Notice>{task.error}</Notice>
            <button
              className="primary"
              disabled={task.busy}
              onClick={() => void task.run(confirmOwner)}
            >
              验证原账号
            </button>
            <a href="/" target="_blank" rel="noopener">
              另开书架
            </a>
          </div>
        </Dialog>
      )}
    </>
  );
}

function SignIn({ login }: { login: (u: User) => void }) {
  const [create, setCreate] = useState(false);
  const task = useTask();
  return (
    <main className="center">
      <form
        className="signin stack"
        onSubmit={(e) => {
          e.preventDefault();
          const fields = new FormData(e.currentTarget);
          void task.run(async () =>
            login(
              await api(
                create ? "/auth/register" : "/auth/login",
                userSchema,
                Object.fromEntries(fields),
              ),
            ),
          );
        }}
      >
        <div className="brand">
          <Feather /> Snow Novel
        </div>
        <h1>{create ? "创建写作账号" : "登录书架"}</h1>
        <label>
          账号
          <input
            name="username"
            required
            autoComplete="username"
            minLength={3}
            maxLength={48}
            placeholder="3 至 48 个字符"
          />
        </label>
        <label>
          密码
          <input
            name="password"
            type="password"
            required
            autoComplete={create ? "new-password" : "current-password"}
            minLength={10}
            maxLength={128}
            placeholder="至少 10 个字符"
          />
        </label>
        <Notice>{task.error}</Notice>
        <button className="primary" disabled={task.busy}>
          {create ? "注册并进入书架" : "登录"}
        </button>
        <button
          type="button"
          onClick={() => {
            task.setError("");
            setCreate(!create);
          }}
        >
          {create ? "已有账号，登录" : "注册新账号"}
        </button>
      </form>
    </main>
  );
}

function Shelf({ user, logout }: { user: User; logout: () => Promise<void> }) {
  const task = useTask();
  const [books, setBooks] = useState<CatalogPreview[]>([]);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [draftError, setDraftError] = useState("");
  const [create, setCreate] = useState<"新书" | "导入旧稿">();
  const [active, setActive] = useState<{
    catalog: Catalog;
    draft?: Draft;
    create?: string;
  }>();
  async function refresh() {
    try {
      setDrafts(await listDrafts(user.id));
      setDraftError("");
    } catch {
      setDraftError("无法读取本机草稿，请保留此浏览器的数据");
    }
    setBooks(await api("/books", bookSchema.array()));
  }
  useEffect(() => {
    void task.run(refresh);
  }, []);
  async function enter(bookId: string, draft?: Draft, newBook?: string) {
    const catalog = await api(bookPath(bookId), catalogSchema);
    if (draft && !catalog.chapters.some((c) => c.id === draft.chapter))
      throw new Error("原章不存在，可将本机草稿另存");
    setActive({ catalog, draft, create: newBook });
    setCreate(undefined);
  }
  if (active)
    return (
      <Desk
        owner={user.id}
        initial={active.catalog}
        recovery={active.draft}
        create={active.create}
        leave={() => {
          setActive(undefined);
          void task.run(refresh);
        }}
      />
    );
  return (
    <>
      <header className="bar">
        <div className="brand">
          <Feather /> Snow Novel
        </div>
        <div className="row">
          {user.username}
          <button
            onClick={() =>
              void task.run(async () => {
                const pending = await listDrafts(user.id).catch(() => null);
                if (
                  (pending === null || pending.length || draftError) &&
                  !confirm(
                    "本机可能仍有未同步的稿件。退出后需登录本账号才能恢复，是否继续？",
                  )
                )
                  return;
                await logout();
              })
            }
          >
            退出
          </button>
        </div>
      </header>
      <main className="shelfPage stack">
        <div className="spread">
          <h1>我的书架</h1>
          <div className="row">
            <button onClick={() => setCreate("导入旧稿")}>
              <Import />
              导入旧稿
            </button>
            <button className="primary" onClick={() => setCreate("新书")}>
              <Plus />
              新书
            </button>
          </div>
        </div>
        {!create && task.error && (
          <Notice>
            {task.error}{" "}
            <button onClick={() => void task.run(refresh)}>重试</button>
          </Notice>
        )}
        <Notice>{draftError}</Notice>
        {drafts.length > 0 && (
          <section className="stack">
            <h2>本机草稿</h2>
            <small>其他标签页可能仍在编辑。只在确认需要时恢复。</small>
            {drafts.map((d) => (
              <div className="spread entry" key={d.key}>
                <div>
                  <strong>{d.edit.body.title}</strong>
                  <p>
                    {books.find((b) => b.id === d.book)?.title} ·{" "}
                    {new Date(d.at).toLocaleString("zh-CN")}
                  </p>
                </div>
                <div className="row">
                  <button onClick={() => saveText(d.edit.body)}>另存</button>
                  <button
                    onClick={() =>
                      void task.run(async () => {
                        if (confirm("只移除所选的这份本机草稿？")) {
                          await forgetDraft(d);
                          await refresh();
                        }
                      })
                    }
                  >
                    移除
                  </button>
                  <button onClick={() => void task.run(() => enter(d.book, d))}>
                    恢复
                  </button>
                </div>
              </div>
            ))}
          </section>
        )}
        {books.length === 0 && !task.busy && !task.error && (
          <section className="empty">
            <BookOpen />
            <h2>从第一章开始</h2>
            <p>可以直接开写，也可以导入已有的 TXT 稿件。</p>
          </section>
        )}
        {books.map((book) => (
          <button
            className="entry spread"
            key={book.id}
            onClick={() => void task.run(() => enter(book.id))}
          >
            <h2>{book.title}</h2>
            <span>
              进入作品 <ArrowUpRight />
            </span>
          </button>
        ))}
      </main>
      {create && (
        <Dialog title={create} close={() => setCreate(undefined)}>
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault();
              const title = String(
                new FormData(e.currentTarget).get("title"),
              ).trim();
              if (!title) return task.setError("请填写书名");
              const plan =
                (e.nativeEvent as SubmitEvent).submitter?.getAttribute(
                  "value",
                ) === "plan";
              void task.run(async () => {
                const book = await api("/books", bookSchema, { title });
                setBooks((previous) => [book, ...previous]);
                await enter(book.id, undefined, plan ? "构思" : create);
              });
            }}
          >
            <label>
              书名
              <input autoFocus name="title" required maxLength={256} />
            </label>
            <small>
              {create === "新书"
                ? "可以先写正文，稍后再补创作目标。"
                : "先建立独立作品，随后上传旧稿。"}
            </small>
            <Notice>{task.error}</Notice>
            <button className="primary" disabled={task.busy}>
              {create === "新书" ? "开始写作" : "选择稿件"}
            </button>
            {create === "新书" && (
              <button value="plan" disabled={task.busy}>
                先写构思或大纲
              </button>
            )}
          </form>
        </Dialog>
      )}
    </>
  );
}
type CatalogPreview = Pick<Catalog, "title" | "id">;
createRoot(document.getElementById("root")!).render(
  <Suspense fallback={<main className="center">正在打开作品…</main>}>
    <App />
  </Suspense>,
);
