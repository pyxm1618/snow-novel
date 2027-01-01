import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type RefObject,
} from "react";
import { EditorContent, useEditor, type Editor } from "@tiptap/react";
import Document from "@tiptap/extension-document";
import Text from "@tiptap/extension-text";
import Paragraph from "@tiptap/extension-paragraph";
import Bold from "@tiptap/extension-bold";
import Italic from "@tiptap/extension-italic";
import UniqueID from "@tiptap/extension-unique-id";
import { UndoRedo } from "@tiptap/extensions";
import { Fragment, Slice } from "@tiptap/pm/model";
import { TextSelection } from "@tiptap/pm/state";
import {
  Bold as BoldIcon,
  Italic as ItalicIcon,
  Undo2,
  Redo2,
  X,
} from "lucide-react";
import {
  chapterName,
  errorText,
  operation,
  saveText,
  type Body,
  type Catalog,
} from "./api";
import {
  documentJSON,
  paragraphs,
  selected,
  point,
  locate,
  length,
  type Point,
  type Selection,
} from "./text";
import type { SaveState, SyncSession } from "./drafts";
import { Notice } from "./ui";

const extensions = [
  Document,
  Text,
  Paragraph.extend({
    addAttributes: () => ({
      indent: {
        default: 0,
        renderHTML: (attrs) => ({
          style: "text-indent: " + attrs.indent + "em",
        }),
      },
    }),
  }),
  Bold,
  Italic,
  UndoRedo,
  UniqueID.configure({ types: ["paragraph"], generateID: operation }),
];
export interface Cursor {
  anchor: Point;
  head: Point;
  scroll: number;
  generation: number;
}
export interface Writer {
  editor: Editor;
  body: () => Body;
  cursor: () => Cursor;
  resume: (cursor: Cursor) => void;
}
export interface Preferences {
  fontSize: number;
  spacing: number;
  alerts: "side" | "live" | "delayed" | "off";
  personality: boolean;
}
export type SelectionAction = "search" | "review" | "hook";
export const defaults: Preferences = {
  fontSize: 20,
  spacing: 2.25,
  alerts: "side",
  personality: true,
};

interface EditorProps {
  catalog: Catalog;
  session: SyncSession;
  state: SaveState;
  writer: RefObject<Writer | null>;
  seed: Body;
  settings: Preferences;
  onSelect: (intent: SelectionAction, selection: Selection) => void;
  openConflict: () => void;
  find: boolean;
  quitFind: () => void;
}
export function Manuscript({
  catalog,
  session,
  state,
  writer,
  seed,
  settings,
  onSelect,
  openConflict,
  find,
  quitFind,
}: EditorProps) {
  const [title, setTitle] = useState(seed.title);
  const [selection, setSelection] = useState<Selection>();
  const [count, setCount] = useState(() => wordCount(seed));
  const [warning, setWarning] = useState("");
  const scroll = useRef<HTMLDivElement>(null);
  const titleRef = useRef(title);
  const [content] = useState(() => documentJSON(seed));
  const editor = useEditor({
    extensions,
    content,
    enableInputRules: false,
    enablePasteRules: false,
    editorProps: {
      attributes: {
        role: "textbox",
        "aria-label": "小说正文",
        "aria-multiline": "true",
        spellcheck: "false",
        autocorrect: "off",
        autocomplete: "off",
      },
      handleDOMEvents: {
        compositionstart() {
          session.composition(true);
          return false;
        },
        compositionend() {
          session.composition(false);
          return false;
        },
      },
      handlePaste(view, event) {
        if (!event.clipboardData?.types.includes("text/plain")) return false;
        const rows = event.clipboardData
          .getData("text/plain")
          .split(/\r\n?|\n/);
        const schema = view.state.schema;
        const nodes = rows.map((line) =>
          schema.node("paragraph", null, line ? [schema.text(line)] : []),
        );
        view.dispatch(
          view.state.tr
            .replaceSelection(new Slice(Fragment.fromArray(nodes), 1, 1))
            .scrollIntoView(),
        );
        return true;
      },
    },
    onUpdate: ({ editor }) => {
      const body = {
        title: titleRef.current,
        paragraphs: paragraphs(editor.state.doc),
      };
      setCount(wordCount(body));
      session.change(body);
    },
    onSelectionUpdate: ({ editor }) => {
      if (editor.view.composing) return;
      const { selection, doc } = editor.state;
      if (
        selection.empty ||
        !selection.$from.parent.isTextblock ||
        !selection.$to.parent.isTextblock
      )
        return setSelection(undefined);
      try {
        setSelection(selected(doc, selection.from, selection.to));
      } catch (error) {
        setWarning(errorText(error));
      }
    },
  });
  useEffect(() => {
    if (!editor) return;
    writer.current = {
      editor,
      body: () => ({
        title: titleRef.current,
        paragraphs: paragraphs(editor.state.doc),
      }),
      cursor() {
        const { doc, selection } = editor.state;
        return {
          anchor: point(doc, Math.max(1, selection.anchor)),
          head: point(doc, Math.min(doc.content.size - 1, selection.head)),
          scroll: scroll.current!.scrollTop,
          generation: session.generation,
        };
      },
      resume(cursor) {
        if (editor.view.composing) return;
        try {
          if (session.generation !== cursor.generation)
            throw new Error("章版本已变化，请重新定位");
          const { doc, tr } = editor.state;
          editor.view.dispatch(
            tr.setSelection(
              TextSelection.create(
                doc,
                locate(doc, cursor.anchor),
                locate(doc, cursor.head),
              ),
            ),
          );
          editor.view.focus();
          scroll.current!.scrollTop = cursor.scroll;
        } catch (error) {
          setWarning(errorText(error));
        }
      },
    };
    return () => {
      writer.current = null;
    };
  }, [editor, session, writer]);
  const [query, setQuery] = useState("");
  function search() {
    if (!editor || !query || editor.view.composing) return;
    const { doc, selection } = editor.state;
    const matches: number[] = [];
    doc.forEach((node, offset) => {
      const text = node.textContent;
      for (
        let index = text.indexOf(query);
        index !== -1;
        index = text.indexOf(query, index + 1)
      )
        matches.push(offset + 1 + index);
    });
    if (!matches.length) return setWarning("本章没有找到这段文字");
    const from = matches.find((offset) => offset >= selection.to) ?? matches[0];
    // Keep find and scroll in one frame so a subsequent lookup bookmarks the visible range.
    editor.view.focus();
    editor
      .chain()
      .setTextSelection({ from, to: from + query.length })
      .scrollIntoView()
      .run();
    setWarning("");
  }
  function editHistory(action: "undo" | "redo") {
    if (!editor) return;
    // History is an explicit focus intent now, not on a future animation frame.
    // A delayed focus can otherwise steal the author's subsequent find input.
    editor.view.focus();
    const chain = editor.chain();
    (action === "undo" ? chain.undo() : chain.redo()).scrollIntoView().run();
  }
  const id = session.cloud.id;
  const volumeId = catalog.chapters.find((c) => c.id === id)?.volume_id;
  const volume = catalog.volumes.find((v) => v.id === volumeId);
  return (
    <section
      className="paper"
      style={
        {
          "--size": settings.fontSize + "px",
          "--spacing": settings.spacing,
        } as CSSProperties
      }
    >
      {find && (
        <form
          className="findbar"
          onSubmit={(e) => {
            e.preventDefault();
            search();
          }}
        >
          <input
            autoFocus
            value={query}
            aria-label="查找本章"
            onChange={(e) => setQuery(e.target.value)}
          />
          <button>下一处</button>
          <button
            type="button"
            onClick={() => {
              quitFind();
              setWarning("");
            }}
          >
            <X />
          </button>
        </form>
      )}
      <div className="paperScroll" ref={scroll}>
        <div className="prose">
          {volume && <div className="volume">{volume.title}</div>}
          <div className="chapterTitle">
            <span>{chapterName(catalog, id)}</span>
            <input
              aria-label="章名"
              value={title}
              placeholder="写个章名"
              onCompositionStart={() => session.composition(true)}
              onCompositionEnd={() => session.composition(false)}
              maxLength={256}
              onChange={(e) => {
                setTitle(e.target.value);
                titleRef.current = e.target.value;
                if (editor)
                  session.change({
                    title: titleRef.current,
                    paragraphs: paragraphs(editor.state.doc),
                  });
              }}
            />
          </div>
          <EditorContent editor={editor} />
        </div>
      </div>
      {selection && selection.text.trim() && editor && (
        <nav
          className="selActions"
          aria-label="选段工具"
          onMouseDown={(e) => e.preventDefault()}
        >
          <button
            onClick={() => editor.chain().focus().toggleBold().run()}
            aria-label="加粗"
          >
            <BoldIcon />
          </button>
          <button
            onClick={() => editor.chain().focus().toggleItalic().run()}
            aria-label="斜体"
          >
            <ItalicIcon />
          </button>
          <button onClick={() => onSelect("search", selection)}>查这段</button>
          <button onClick={() => onSelect("review", selection)}>审选段</button>
          <button onClick={() => onSelect("hook", selection)}>标伏笔</button>
        </nav>
      )}
      <Notice>{warning}</Notice>
      <footer className="spread">
        <div className="row">
          <button
            title="撤销"
            aria-label="撤销"
            onClick={() => editHistory("undo")}
          >
            <Undo2 />
          </button>
          <button
            title="重做"
            aria-label="重做"
            onClick={() => editHistory("redo")}
          >
            <Redo2 />
          </button>
          <span role="status">
            {!state.dirty
              ? "已存云端 · 版本 " + state.version
              : state.local
                ? "已存本机"
                : "待保存"}
            {state.syncing ? " · 同步中" : ""}
          </span>
          {state.message && (
            <button
              className="rust"
              onClick={() =>
                state.conflict ? openConflict() : void session.flush()
              }
            >
              {state.message} · {state.conflict ? "对照" : "重试"}
            </button>
          )}
          {state.dirty && (
            <button
              onClick={() => writer.current && saveText(writer.current.body())}
            >
              另存
            </button>
          )}
        </div>
        <span>{count.toLocaleString()} 字</span>
      </footer>
    </section>
  );
}
function wordCount(body: Body) {
  return body.paragraphs.reduce(
    (n, p) => n + length(p.text.replace(/\s/g, "")),
    0,
  );
}
