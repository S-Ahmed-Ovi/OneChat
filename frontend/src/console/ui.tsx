import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";

// ------------------------------------------------------------------------------------------- icons (style-guide grid)
const P: Record<string, string[]> = {
  home: ["M3 10.5 12 3l9 7.5", "M5 9.5V20h14V9.5"],
  file: ["M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z", "M14 3v5h5", "M9 13h6M9 17h4"],
  globe: ["M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18", "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z"],
  zap: ["M13 2 4 14h7l-1 8 9-12h-7z"],
  sliders: ["M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12", "M16 4v4M10 10v4M18 16v4"],
  layers: ["m12 3 9 5-9 5-9-5z", "m3 13 9 5 9-5"],
  message: ["M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"],
  key: ["M12 12a4 4 0 1 0-4 7 4 4 0 0 0 4-7z", "m11 12 9-9M17 6l3 3M15 8l2 2"],
  upload: ["M12 15V4", "m7 9 5-5 5 5", "M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"],
  download: ["M12 4v11", "m7 10 5 5 5-5", "M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"],
  x: ["M6 6l12 12M18 6 6 18"],
  check: ["m5 12.5 4.5 4.5L19 7.5"],
  alert: ["M10.3 4.2 2.6 17.5A2 2 0 0 0 4.3 20.5h15.4a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0z", "M12 9.5v4M12 17h.01"],
  copy: ["M8 8h12v12H8z", "M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"],
  refresh: ["M20 11a8 8 0 0 0-14.3-4.9L4 8", "M4 3v5h5", "M4 13a8 8 0 0 0 14.3 4.9L20 16", "M20 21v-5h-5"],
  trash: ["M4 7h16", "M10 11v6M14 11v6", "M6 7l1 13h10l1-13", "M9 7V4h6v3"],
  send: ["M4 12 20 4l-6 16-3-7z", "m11 13 9-9"],
  up: ["M7 10v11H4V10z", "M7 10l4-7a2.5 2.5 0 0 1 3 3l-1 4h5.5a2 2 0 0 1 2 2.3l-1.2 7A2 2 0 0 1 17.3 21H7"],
  menu: ["M4 6h16M4 12h16M4 18h16"],
  plus: ["M12 5v14M5 12h14"],
  db: ["M4.5 5.5c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3-3.4-3-7.5-3-7.5 1.3-7.5 3z", "M4.5 5.5v13c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3v-13", "M4.5 12c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3"],
  clock: ["M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z", "M12 7v5l3 2"],
  sun: ["M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0z", "M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"],
  moon: ["M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"],
  edit: ["M4 20h4L19 9l-4-4L4 16z", "m13.5 6.5 4 4"],
  shield: ["M12 3 4.5 6v6c0 4.5 3.2 7.7 7.5 9 4.3-1.3 7.5-4.5 7.5-9V6z"],
  user: ["M12 13a4 4 0 1 0 0-8 4 4 0 0 0 0 8z", "M20 21a8 8 0 0 0-16 0"],
  out: ["M15 4h4a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-4", "M10 17l5-5-5-5", "M15 12H4"],
  users: ["M16 20v-1a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v1", "M9.5 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z", "M21 20v-1a4 4 0 0 0-3-3.9", "M15.5 3.1a4 4 0 0 1 0 7.8"],
  cpu: ["M7 7h10v10H7z", "M10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4"],
  list: ["M8 6h12M8 12h12M8 18h12", "M4 6h.01M4 12h.01M4 18h.01"],
  inbox: ["M3 13h5l1.5 3h5L16 13h5", "M5.5 5h13L21 13v6H3v-6z"],
  activity: ["M3 12h4l3-8 4 16 3-8h4"],
  search: ["M10.5 17a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13z", "m20 20-4.8-4.8"],
  palette: ["M12 3a9 9 0 1 0 0 18c1.1 0 2-.9 2-2 0-.5-.2-1-.5-1.3-.3-.4-.5-.8-.5-1.3 0-1.1.9-2 2-2h2.4A4.6 4.6 0 0 0 21 9.8C21 6 17 3 12 3z", "M7.5 11.5h.01M10 7.5h.01M15 7.5h.01"],
};

export function Icon({ name, size, rotate }: { name: string; size?: "sm" | "lg"; rotate?: number }) {
  return (
    <svg viewBox="0 0 24 24" className={`i${size ? " " + size : ""}`} aria-hidden="true" focusable="false">
      <g transform={rotate ? `rotate(${rotate} 12 12)` : undefined}>{(P[name] || []).map((d, i) => <path key={i} d={d} />)}</g>
    </svg>
  );
}

// ------------------------------------------------------------------------------------------- controls
export function Button({ kind = "secondary", size, loading, icon, children, className = "", ...rest }: any) {
  return (
    <button type="button" className={`btn ${kind}${size ? " " + size : ""}${loading ? " is-loading" : ""} ${className}`}
      aria-busy={loading || undefined} {...rest}>
      {icon && <Icon name={icon} size="sm" />}
      {children}
    </button>
  );
}

export function Field({ label, hint, error, children, htmlFor }: any) {
  return (
    <div className="field">
      {label && <label htmlFor={htmlFor}>{label}</label>}
      {children}
      {error ? <div className="hint err" role="alert">{error}</div> : hint ? <div className="hint">{hint}</div> : null}
    </div>
  );
}

export function Switch({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <label className="row" style={{ gap: 10, cursor: "pointer" }}>
      <button type="button" role="switch" aria-checked={checked} className="switch" aria-label={label} onClick={() => onChange(!checked)} />
      <span>{label}</span>
    </label>
  );
}

export function Seg({ value, options, onChange, label }: { value: string; options: [string, string][]; onChange: (v: string) => void; label: string }) {
  return (
    <div className="seg" role="group" aria-label={label}>
      {options.map(([v, l]) => (
        <button key={v} type="button" aria-pressed={value === v} onClick={() => onChange(v)}>{l}</button>
      ))}
    </div>
  );
}

const STATUS: Record<string, [string, string]> = {
  ready: ["b-ok", "Ready"], failed: ["b-bad", "Failed"], queued: ["b-neutral", "Queued"], parsing: ["b-info live", "Reading"],
  chunking: ["b-info live", "Splitting"], embedding: ["b-info live", "Embedding"], indexing: ["b-info live", "Indexing"],
  deleting: ["b-warn", "Deleting"], published: ["b-ok", "Published"], draft: ["b-neutral", "Draft"], archived: ["b-neutral", "Archived"],
  answered: ["b-ok", "Answered"], out_of_scope: ["b-warn", "Out of scope"], no_answer: ["b-warn", "No answer"],
  smalltalk: ["b-neutral", "Small talk"], error: ["b-bad", "Error"], truncated: ["b-bad", "Cut off"], over_quota: ["b-bad", "Over quota"],
  busy: ["b-warn", "Busy"], ok: ["b-ok", "OK"], running: ["b-info live", "Crawling"], succeeded: ["b-ok", "Done"],
  revoked: ["b-neutral", "Revoked"], active: ["b-ok", "Active"], disabled: ["b-neutral", "Disabled"],
  pending: ["b-warn", "Pending"], rejected: ["b-neutral", "Rejected"], suspended: ["b-bad", "Suspended"],
  trialing: ["b-info", "Trial"], past_due: ["b-warn", "Past due"], paused: ["b-bad", "Paused"], canceled: ["b-neutral", "Canceled"],
};

export function Status({ value }: { value: string | null | undefined }) {
  const [cls, label] = STATUS[value || ""] || ["b-neutral", value || "—"];
  return <span className={`badge ${cls}`}>{label}</span>;
}

export function Empty({ icon = "file", title, children, action }: any) {
  return (
    <div className="empty">
      <Icon name={icon} size="lg" />
      <h3>{title}</h3>
      {children && <p>{children}</p>}
      {action}
    </div>
  );
}

export function Skeleton({ lines = 4 }: { lines?: number }) {
  return <div className="sk" aria-busy="true" aria-label="Loading">{Array.from({ length: lines }, (_, i) => <i key={i} style={{ width: `${90 - i * 12}%` }} />)}</div>;
}

export function Ring({ value }: { value: number }) {
  const r = 12, c = 2 * Math.PI * r;
  return (
    <svg className="ring" viewBox="0 0 32 32" role="img" aria-label={`${Math.round(value)}%`}>
      <circle className="bgc" cx="16" cy="16" r={r} />
      <circle className="fg" cx="16" cy="16" r={r} strokeDasharray={c} strokeDashoffset={c * (1 - Math.max(0, Math.min(100, value)) / 100)} />
    </svg>
  );
}

export function Dialog({ title, onClose, children, footer }: any) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    const first = ref.current?.querySelector<HTMLElement>("input,textarea,select,button:not([data-close])");
    first?.focus();
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "Tab" && ref.current) {
        const items = Array.from(ref.current.querySelectorAll<HTMLElement>("input,textarea,select,button,a[href]")).filter((x) => !(x as any).disabled);
        if (!items.length) return;
        if (e.shiftKey && document.activeElement === items[0]) { e.preventDefault(); items[items.length - 1].focus(); }
        else if (!e.shiftKey && document.activeElement === items[items.length - 1]) { e.preventDefault(); items[0].focus(); }
      }
    };
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("keydown", key); prev?.focus(); };
  }, []);
  return (
    <div className="scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="dialog" role="dialog" aria-modal="true" aria-label={title} ref={ref}>
        <div className="hd"><h2>{title}</h2><Button kind="ghost" className="icon" icon="x" aria-label="Close" data-close onClick={onClose} /></div>
        <div className="bd">{children}</div>
        {footer && <div className="ft">{footer}</div>}
      </div>
    </div>
  );
}

/** Side panel for details: keeps the table visible behind it (not a modal-for-everything). */
export function Drawer({ title, onClose, children, footer }: any) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("keydown", key); prev?.focus?.(); };
  }, []);
  return (
    <div className="drawer-scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <aside className="drawer" role="dialog" aria-modal="true" aria-label={title} tabIndex={-1} ref={ref}>
        <div className="hd"><h2>{title}</h2><Button kind="ghost" className="icon" icon="x" aria-label="Close" onClick={onClose} /></div>
        <div className="bd">{children}</div>
        {footer && <div className="ft">{footer}</div>}
      </aside>
    </div>
  );
}

// ------------------------------------------------------------------------------------------- toasts
type Toast = { id: number; text: string; bad?: boolean };
const ToastCtx = createContext<(text: string, bad?: boolean) => void>(() => {});
export const useToast = () => useContext(ToastCtx);

export function Toasts({ children }: any) {
  const [items, setItems] = useState<Toast[]>([]);
  const push = useCallback((text: string, bad = false) => {
    const id = Date.now() + Math.random();
    setItems((x) => [...x.slice(-2), { id, text, bad }]);
    setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), bad ? 7000 : 3500);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {items.map((t) => (
          <div key={t.id} className={`toast${t.bad ? " bad" : ""}`}><Icon name={t.bad ? "alert" : "check"} />{t.text}</div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

// ------------------------------------------------------------------------------------------- data hook
export function useLoad<T>(fn: () => Promise<T>, deps: any[] = []) {
  const [data, setData] = useState<T | undefined>(undefined);
  const [error, setError] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const seq = useRef(0);
  const reload = useCallback(async () => {
    const n = ++seq.current;
    setLoading(true);
    try {
      const d = await fn();
      if (n === seq.current) { setData(d); setError(""); }
    } catch (e: any) {
      if (n === seq.current) setError(e?.message || "Could not load.");
    } finally {
      if (n === seq.current) setLoading(false);
    }
  }, deps);
  useEffect(() => { reload(); }, [reload]);
  return { data, error, loading, reload, setData };
}

export function ErrorNote({ text, retry }: { text: string; retry?: () => void }) {
  return (
    <div className="note bad" role="alert"><Icon name="alert" /><div style={{ flex: 1 }}>{text}</div>{retry && <Button size="sm" onClick={retry}>Try again</Button>}</div>
  );
}

// ------------------------------------------------------------------------------------------- formatting
export const fmtInt = (n: number | null | undefined) => (n == null ? "—" : new Intl.NumberFormat("en").format(n));
export const fmtPct = (x: number | null | undefined, d = 0) => (x == null ? "—" : `${(x * 100).toFixed(d)}%`);
export const fmtMs = (ms: number | null | undefined) => (ms == null || ms < 0 ? "—" : ms >= 1000 ? `${(ms / 1000).toFixed(ms >= 10000 ? 0 : 1)} s` : `${Math.round(ms)} ms`);
export const fmtBytes = (b: number | null | undefined) => b == null ? "—" : b >= 1e9 ? `${(b / 1e9).toFixed(1).replace(/\.0$/, "")} GB` : b >= 1e6 ? `${(b / 1e6).toFixed(1)} MB` : b >= 1e3 ? `${Math.round(b / 1e3)} KB` : `${b} B`;
export const fmtUsd = (x: number) => (x < 0.01 && x > 0 ? `$${x.toFixed(4)}` : `$${x.toFixed(2)}`);
export function fmtAgo(iso: string | null | undefined): string {
  if (!iso) return "—";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 86400 * 30) return `${Math.floor(s / 86400)} d ago`;
  return new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

/** Characters as people count them (grapheme clusters), so Bangla conjuncts count once. */
export function graphemes(s: string): number {
  const Seg = (Intl as any).Segmenter;
  if (!Seg) return Array.from(s).length;
  let n = 0;
  for (const _ of new Seg("bn", { granularity: "grapheme" }).segment(s)) n++;
  return n;
}

export async function copyText(text: string, toast: (t: string) => void) {
  try { await navigator.clipboard.writeText(text); toast("Copied."); } catch { toast("Copy is blocked in this browser. Select the text instead."); }
}
