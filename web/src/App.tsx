import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { diff, type Id } from "./crdt";
import { DocSync } from "./sync";

type Doc = { title: string; can_edit: boolean; edit_token: string | null; view_token: string };

const chars = (s: string) => [...s].length;
const toUnits = (s: string, n: number) => [...s].slice(0, n).join("").length;

export function App() {
  const token = location.pathname.replace(/^\/d\//, "").replace(/^\//, "");
  return token ? <Editor token={token} /> : <Home />;
}

function Home() {
  const [title, setTitle] = useState("");
  const [error, setError] = useState("");
  async function create(e: React.FormEvent) {
    e.preventDefault();
    const r = await fetch("/api/docs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    }).catch(() => null);
    if (!r?.ok) return setError("The document could not be created. Check that the server is running, then try again.");
    const doc = (await r.json()) as { edit_token: string };
    location.assign(`/d/${doc.edit_token}`);
  }
  return (
    <main className="home">
      <h1>CoWrite</h1>
      <p>Write together in one document. Changes made offline are merged when you reconnect.</p>
      <form onSubmit={create}>
        <label htmlFor="title">Document title</label>
        <input id="title" value={title} onChange={(e) => setTitle(e.target.value)} required maxLength={120} autoFocus />
        <button>Create document</button>
      </form>
      {error && <p role="alert">{error}</p>}
    </main>
  );
}

function Editor({ token }: { token: string }) {
  const [doc, setDoc] = useState<Doc | null>(null);
  const [missing, setMissing] = useState(false);
  const [name, setName] = useState(() => localStorage.getItem("name") ?? "Guest");
  const [, redraw] = useState(0);
  const sync = useRef<DocSync | null>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const caret = useRef<{ start: Id | null; end: Id | null }>({ start: null, end: null });

  useEffect(() => {
    fetch(`/api/docs/${token}`).then(async (r) => (r.ok ? setDoc((await r.json()) as Doc) : setMissing(true)));
  }, [token]);

  useEffect(() => {
    if (!doc) return;
    document.title = `${doc.title} - CoWrite`;
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const s = new DocSync(`${scheme}://${location.host}/ws/${token}`, crypto.randomUUID().slice(0, 12), name, () => redraw((n) => n + 1));
    sync.current = s;
    s.connect();
    return () => s.close();
    // The name is read once per connection; changing it applies on the next visit.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc, token]);

  const s = sync.current;
  const text = s?.doc.text() ?? "";

  // Someone else's edit must not move this person's cursor away from the text it was next to.
  useLayoutEffect(() => {
    const el = area.current;
    if (!el || !s || document.activeElement !== el) return;
    el.setSelectionRange(toUnits(text, s.doc.indexOf(caret.current.start)), toUnits(text, s.doc.indexOf(caret.current.end)));
  }, [text, s]);

  function remember() {
    const el = area.current;
    if (!el || !s) return;
    const at = (n: number) => s.doc.anchorAt(chars(el.value.slice(0, n)));
    caret.current = { start: at(el.selectionStart), end: at(el.selectionEnd) };
  }

  if (missing) return <main className="home"><h1>Document not found</h1><p>Check the link, or <a href="/">create a new document</a>.</p></main>;
  if (!doc || !s) return <main className="home"><p>Opening document…</p></main>;

  const link = (t: string) => `${location.origin}/d/${t}`;
  return (
    <main className="editor">
      <header>
        <h1>{doc.title}</h1>
        <p role="status" data-status={s.status}>
          {s.status === "live" ? (s.unsent ? "Saving…" : "All changes saved") : `Offline. ${s.unsent ? "Your changes are kept and will be sent." : "Reconnecting…"}`}
        </p>
      </header>
      <textarea
        ref={area}
        aria-label="Document text"
        value={text}
        readOnly={!doc.can_edit}
        spellCheck
        placeholder={doc.can_edit ? "Start writing" : "Nothing written yet"}
        onChange={(e) => {
          const d = diff(text, e.target.value);
          s.edit(d.index, d.remove, d.text);
          remember();
        }}
        onSelect={() => { remember(); s.cursor(caret.current.end); }}
      />
      <aside>
        <h2>People here</h2>
        <ul>
          <li>{name} (you)</li>
          {s.peers.map((p) => (
            <li key={p.site}>{p.name}, line {text.slice(0, toUnits(text, s.doc.indexOf(p.at))).split("\n").length}</li>
          ))}
        </ul>
        <label htmlFor="name">Your name</label>
        <input id="name" value={name} maxLength={40} onChange={(e) => { setName(e.target.value); localStorage.setItem("name", e.target.value); }} />
        <p className="hint">Others see a new name after you reload.</p>
        <h2>Share</h2>
        {doc.edit_token && <button onClick={() => navigator.clipboard.writeText(link(doc.edit_token!))}>Copy editing link</button>}
        <button onClick={() => navigator.clipboard.writeText(link(doc.view_token))}>Copy view-only link</button>
      </aside>
    </main>
  );
}
