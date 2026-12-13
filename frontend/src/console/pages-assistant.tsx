import { useEffect, useMemo, useRef, useState } from "react";
import { api, request, sse, t } from "./api";
import { render as renderMd } from "../widget/md";
import { Waterfall } from "./charts";
import { PageHead } from "./pages-knowledge";
import {
  Button, Dialog, Empty, ErrorNote, Field, Icon, Seg, Skeleton, Status, Switch, copyText, fmtAgo, fmtMs,
  useLoad, useToast,
} from "./ui";

// =========================================================================================== assistant style
const words = (s: string) => (s || "").trim().split(/\s+/).filter(Boolean).length;
const NOTE_OUTLINE = `About us:
Our customers:
What to recommend or mention:
Words we use (and avoid):
Good next step for the customer:`;

const STYLE_FIELDS: [string, string, string][] = [
  ["tone", "Tone", "How the assistant sounds."],
  ["length", "Answer length", "Short answers are faster and cheaper."],
  ["role", "Role", "What the assistant is there to do."],
  ["address", "Bangla form of address", "Used when the reply is in Bangla."],
  ["emoji", "Emoji", ""],
];

/** Labelled style choices. They compile into a short, fixed instruction block (see rag/style.py). */
export function Prompts({ tid, go }: { tid: string; go: (h: string) => void }) {
  const toast = useToast();
  const { data, error, loading, reload } = useLoad<any>(() => api(`${t(tid)}/assistant-style`), [tid]);
  const [f, setF] = useState<any>(null);
  const [err, setErr] = useState<{ text: string; field?: string }>({ text: "" });
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (data) setF(data.style); }, [data]);
  const dirty = Boolean(f && data && JSON.stringify(f) !== JSON.stringify(data.style));
  const fe = (k: string) => (err.field === `style.${k}` ? err.text : undefined);
  const o = data?.options;
  return (
    <>
      <PageHead title="Assistant style" sub="Choose how the assistant talks. Answers always come only from your knowledge; these choices change tone and form, not facts." />
      {error && <ErrorNote text={error} retry={reload} />}
      {!f || !o ? (loading ? <Skeleton lines={8} /> : null) : (
        <div className="grid g-side">
          <form className="card" onSubmit={async (e) => {
            e.preventDefault(); setBusy(true); setErr({ text: "" });
            try {
              await api(`${t(tid)}/assistant-style`, { method: "PUT", body: { style: f, expected_version: data.settings_version } });
              toast("Style saved. New answers use it right away."); reload();
            } catch (x: any) { setErr({ text: x.message, field: x.details?.field }); } finally { setBusy(false); }
          }}>
            <div className="hd"><div><h2>Style</h2><p>Saved as a new settings version; earlier cached answers retire.</p></div></div>
            <div className="bd stack" style={{ gap: 18 }}>
              {err.text && !err.field?.startsWith("style.") && <div className="note bad" role="alert"><Icon name="alert" />{err.text}</div>}
              {STYLE_FIELDS.map(([k, label, hint]) => (
                <div key={k} className="style-row">
                  <div><b>{label}</b>{hint && <div className="small muted">{hint}</div>}</div>
                  <Seg label={label} value={f[k]} onChange={(v: string) => setF({ ...f, [k]: v })} options={o[k].map((x: any) => [x.value, x.label])} />
                </div>
              ))}
              <div className="style-row">
                <div><b>When the answer isn't in your knowledge</b><div className="small muted">The assistant always says it doesn't know instead of guessing.</div></div>
                <Seg label="When the answer is missing" value={f.unknown} onChange={(v: string) => setF({ ...f, unknown: v })} options={o.unknown.map((x: any) => [x.value, x.label])} />
              </div>
              {f.unknown === "contact" && (
                <Field label="Contact to show" htmlFor="st-c" hint="Phone, email, WhatsApp or a page address" error={fe("contact")}>
                  <input id="st-c" className="input" maxLength={o.limits.contact} value={f.contact} onChange={(e) => setF({ ...f, contact: e.target.value })} /></Field>
              )}
              <fieldset className="stack" style={{ gap: 8, border: 0, padding: 0, margin: 0 }}>
                <legend><b>Topics to avoid</b></legend>
                <div className="checks">{o.avoid.map((x: any) => (
                  <label key={x.value} className="check"><input type="checkbox" checked={f.avoid.includes(x.value)}
                    onChange={(e) => setF({ ...f, avoid: e.target.checked ? [...f.avoid, x.value] : f.avoid.filter((a: string) => a !== x.value) })} /><span>{x.label}</span></label>
                ))}</div>
                {fe("avoid") && <div className="small" style={{ color: "var(--danger)" }}>{fe("avoid")}</div>}
              </fieldset>
              <div className="stack" style={{ gap: 6 }}>
                <div className="row" style={{ justifyContent: "space-between", alignItems: "baseline" }}>
                  <label htmlFor="st-n"><b>Additional information</b> <span className="muted small">(optional)</span></label>
                  {!f.note.trim() && <button type="button" className="linkish small" onClick={() => setF({ ...f, note: NOTE_OUTLINE })}>Start from an outline</button>}
                </div>
                <div className="small muted" id="st-n-hint">Tell the assistant about your business and customers, what to recommend or mention, and the words you use. It shapes emphasis and wording; facts customers ask about (prices, hours, policies) belong in Documents or FAQs, so answers can show a source.</div>
                <textarea id="st-n" className="ta" rows={9} aria-describedby="st-n-hint st-n-count" maxLength={o.limits.note_chars} value={f.note}
                  placeholder={"About us: we sell refurbished laptops with a 1-year warranty.\nOur customers: mostly students and first-time buyers.\nWhat to recommend: the 2-year warranty for laptops over ৳40,000."}
                  onChange={(e) => setF({ ...f, note: e.target.value })} />
                <div className="ed-foot"><span>{fe("note") ? <span style={{ color: "var(--danger)" }} role="alert">{fe("note")}</span> : "Written in English, Bangla or both."}</span>
                  <span id="st-n-count" className="num" style={words(f.note) > o.limits.note_words ? { color: "var(--danger)" } : undefined}>{words(f.note)} / {o.limits.note_words} words</span></div>
              </div>
            </div>
            <div className="ft"><Button kind="ghost" disabled={!dirty} onClick={() => setF(data.style)}>Discard</Button>
              <Button kind="primary" type="submit" loading={busy} disabled={!dirty || words(f.note) > o.limits.note_words}>Save style</Button></div>
          </form>
          <div className="stack" style={{ gap: 16, alignSelf: "start" }}>
            <div className="card">
              <div className="hd"><div><h2>What the assistant is told</h2><p>Your saved style, after OneChat's fixed safety rules.</p></div></div>
              <div className="bd"><pre className="style-preview">{data.preview}</pre>
                <p className="small muted" style={{ marginTop: 10 }}>The same text goes with every answer, so answers stay fast and cost the same.</p></div>
            </div>
            <div className="card"><div className="bd"><b>Try it</b><p className="small muted" style={{ margin: "6px 0 12px" }}>{dirty ? "Ask a few questions with these changes before you save them. Unsaved tries never use the cache." : "Ask a few questions in the Playground."}</p>
              <Button size="sm" icon="message" onClick={() => {
                if (dirty) { try { sessionStorage.setItem("oc:draft:style", JSON.stringify(f)); } catch { /* private mode */ } }
                go(dirty ? "playground?draft=1" : "playground");
              }}>{dirty ? "Try unsaved changes" : "Open Playground"}</Button></div></div>
          </div>
        </div>
      )}
    </>
  );
}

// =========================================================================================== glossary + patterns
const csvList = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);

export function Vocabulary({ tid }: { tid: string }) {
  const toast = useToast();
  const g = useLoad<any[]>(() => api(`${t(tid)}/glossary`), [tid]);
  const p = useLoad<any[]>(() => api(`${t(tid)}/entity-patterns`), [tid]);
  const [term, setTerm] = useState<any>(null);
  const [pat, setPat] = useState<any>(null);
  const [err, setErr] = useState("");
  const [saving, setSaving] = useState(false);
  const saveTerm = async () => {
    setSaving(true); setErr("");
    try {
      await api(`${t(tid)}/glossary`, { method: "PUT", body: { canonical: term.canonical, variants_en: csvList(term.variants_en), variants_roman: csvList(term.variants_roman),
        variants_bn: csvList(term.variants_bn), expand_en: term.expand_en, expand_bn: term.expand_bn, in_scope: term.in_scope } });
      setTerm(null); toast("Term saved."); g.reload();
    } catch (e: any) { setErr(e.message); } finally { setSaving(false); }
  };
  const savePat = async () => {
    setSaving(true); setErr("");
    try {
      await api(`${t(tid)}/entity-patterns`, { method: "PUT", body: { name: pat.name, kind: pat.kind, pattern: pat.kind === "regex" ? pat.pattern : "",
        keywords: pat.kind === "keywords" ? csvList(pat.keywords) : [], normalize: pat.normalize, mode: pat.mode, boost: Number(pat.boost), is_enabled: true } });
      setPat(null); toast("Pattern saved."); p.reload();
    } catch (e: any) { setErr(e.details?.problem || e.message); } finally { setSaving(false); }
  };
  const del = async (url: string, reload: () => void) => {
    if (!confirm("Delete this entry?")) return;
    try { await api(url, { method: "DELETE" }); toast("Deleted."); reload(); } catch (e: any) { toast(e.message, true); }
  };
  return (
    <>
      <PageHead title="Vocabulary" sub="Teach the assistant your product names and how people spell them in English, Banglish and Bangla, so every wording finds the same answer." />
      <div className="stack">
        <div className="card">
          <div className="hd"><div><h2>Glossary</h2><p>One product or term per row, with the spellings visitors use.</p></div>
            <Button icon="plus" onClick={() => { setErr(""); setTerm({ canonical: "", variants_en: "", variants_roman: "", variants_bn: "", expand_en: "", expand_bn: "", in_scope: true }); }}>Add term</Button></div>
          {g.error && <div className="bd"><ErrorNote text={g.error} retry={g.reload} /></div>}
          {!g.data && g.loading ? <Skeleton /> : (g.data || []).length === 0 ? <Empty icon="layers" title="No terms yet">Example: “bKash” with variants “bikash”, “বিকাশ”.</Empty> : (
            <div className="tbl-wrap"><table className="tbl">
              <thead><tr><th>Term</th><th>English</th><th>Banglish</th><th>বাংলা</th><th>In scope</th><th /></tr></thead>
              <tbody>{g.data!.map((x) => (
                <tr key={x.id}><td style={{ fontWeight: 500 }}>{x.canonical}</td><td>{(x.variants_en || []).join(", ")}</td><td>{(x.variants_roman || []).join(", ")}</td>
                  <td lang="bn">{(x.variants_bn || []).join(", ")}</td><td>{x.in_scope ? "Yes" : "No"}</td>
                  <td className="r" style={{ whiteSpace: "nowrap" }}>
                    <Button size="sm" kind="ghost" className="icon" icon="edit" aria-label={`Edit ${x.canonical}`} onClick={() => { setErr(""); setTerm({ ...x, variants_en: (x.variants_en || []).join(", "), variants_roman: (x.variants_roman || []).join(", "), variants_bn: (x.variants_bn || []).join(", ") }); }} />
                    <Button size="sm" kind="ghost" className="icon" icon="trash" aria-label={`Delete ${x.canonical}`} onClick={() => del(`${t(tid)}/glossary/${x.id}`, g.reload)} /></td></tr>
              ))}</tbody>
            </table></div>
          )}
        </div>
        <div className="card">
          <div className="hd"><div><h2>Codes and names to match exactly</h2><p>Order numbers, plan codes or SKUs. Matching passages are boosted, or used exclusively.</p></div>
            <Button icon="plus" onClick={() => { setErr(""); setPat({ name: "", kind: "regex", pattern: "", keywords: "", normalize: "upper_nospace", mode: "boost", boost: 2 }); }}>Add pattern</Button></div>
          {!p.data && p.loading ? <Skeleton /> : (p.data || []).length === 0 ? <Empty icon="key" title="No patterns yet">Example: plan codes like “AB-1” with the pattern <code>AB-?\d</code>.</Empty> : (
            <div className="tbl-wrap"><table className="tbl">
              <thead><tr><th>Name</th><th>Matches</th><th>Effect</th><th /></tr></thead>
              <tbody>{p.data!.map((x) => (
                <tr key={x.id}><td style={{ fontWeight: 500 }}>{x.name}</td><td className="mono">{x.kind === "regex" ? x.pattern : (x.keywords || []).join(", ")}</td>
                  <td>{x.mode === "filter" ? "Only matching passages" : `Boost ×${x.boost}`}</td>
                  <td className="r"><Button size="sm" kind="ghost" className="icon" icon="trash" aria-label={`Delete ${x.name}`} onClick={() => del(`${t(tid)}/entity-patterns/${x.id}`, p.reload)} /></td></tr>
              ))}</tbody>
            </table></div>
          )}
        </div>
      </div>
      {term && (
        <Dialog title={term.id ? "Edit term" : "Add term"} onClose={() => setTerm(null)}
          footer={<><Button kind="ghost" onClick={() => setTerm(null)}>Cancel</Button><Button kind="primary" loading={saving} onClick={saveTerm}>Save term</Button></>}>
          {err && <div className="note bad"><Icon name="alert" />{err}</div>}
          <Field label="Term" htmlFor="g-c"><input id="g-c" className="input" value={term.canonical} onChange={(e) => setTerm({ ...term, canonical: e.target.value })} /></Field>
          <div className="grid g3">
            <Field label="English spellings" htmlFor="g-e" hint="Comma separated"><input id="g-e" className="input" value={term.variants_en} onChange={(e) => setTerm({ ...term, variants_en: e.target.value })} /></Field>
            <Field label="Banglish spellings" htmlFor="g-r"><input id="g-r" className="input" value={term.variants_roman} onChange={(e) => setTerm({ ...term, variants_roman: e.target.value })} /></Field>
            <Field label="বাংলা বানান" htmlFor="g-b"><input id="g-b" lang="bn" className="input" value={term.variants_bn} onChange={(e) => setTerm({ ...term, variants_bn: e.target.value })} /></Field>
          </div>
          <div className="grid g2">
            <Field label="Also search for (English)" htmlFor="g-xe" hint="Extra words added to searches"><input id="g-xe" className="input" value={term.expand_en} onChange={(e) => setTerm({ ...term, expand_en: e.target.value })} /></Field>
            <Field label="Also search for (বাংলা)" htmlFor="g-xb"><input id="g-xb" lang="bn" className="input" value={term.expand_bn} onChange={(e) => setTerm({ ...term, expand_bn: e.target.value })} /></Field>
          </div>
          <Switch checked={term.in_scope} onChange={(v) => setTerm({ ...term, in_scope: v })} label="Questions about this term are in scope" />
        </Dialog>
      )}
      {pat && (
        <Dialog title="Add pattern" onClose={() => setPat(null)}
          footer={<><Button kind="ghost" onClick={() => setPat(null)}>Cancel</Button><Button kind="primary" loading={saving} onClick={savePat}>Save pattern</Button></>}>
          {err && <div className="note bad"><Icon name="alert" />{err}</div>}
          <div className="grid g2">
            <Field label="Name" htmlFor="p-n" hint="Letters and underscores, e.g. plan_code"><input id="p-n" className="input" value={pat.name} onChange={(e) => setPat({ ...pat, name: e.target.value })} /></Field>
            <Field label="Kind"><Seg label="Kind" value={pat.kind} onChange={(v) => setPat({ ...pat, kind: v })} options={[["regex", "Pattern"], ["keywords", "List of words"]]} /></Field>
          </div>
          {pat.kind === "regex"
            ? <Field label="Pattern" htmlFor="p-p" hint="A regular expression, e.g. AB-?\d"><input id="p-p" className="input mono" value={pat.pattern} onChange={(e) => setPat({ ...pat, pattern: e.target.value })} /></Field>
            : <Field label="Words" htmlFor="p-k" hint="Comma separated"><input id="p-k" className="input" value={pat.keywords} onChange={(e) => setPat({ ...pat, keywords: e.target.value })} /></Field>}
          <div className="grid g2">
            <Field label="Effect"><Seg label="Effect" value={pat.mode} onChange={(v) => setPat({ ...pat, mode: v })} options={[["boost", "Boost matches"], ["filter", "Only matches"]]} /></Field>
            {pat.mode === "boost" && <Field label="Boost" htmlFor="p-b"><input id="p-b" className="input" type="number" min={0} max={10} step={0.5} style={{ width: 100 }} value={pat.boost} onChange={(e) => setPat({ ...pat, boost: e.target.value })} /></Field>}
          </div>
        </Dialog>
      )}
    </>
  );
}

// =========================================================================================== branding studio
function lum(hex: string): number {
  const c = (v: number) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
  const h = hex.replace("#", "");
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
  return 0.2126 * c(r) + 0.7152 * c(g) + 0.0722 * c(b);
}
export function contrast(a: string, b: string): number {
  const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
}
/** Same rule as the server: white text if it reaches 4.5:1, else near-black, else black. */
export function onBrand(hex: string): string {
  return ["#FFFFFF", "#16121A", "#000000"].find((c) => c === "#000000" || contrast(hex, c) >= 4.5)!;
}
const SWATCHES = ["#A8156A", "#1D4ED8", "#0F766E", "#15803D", "#B45309", "#B91C1C", "#6D28D9", "#18161C", "#F9A8D4", "#FACC15"];

declare global { interface Window { OneChat?: any } }

function loadWidgetScript(): Promise<void> {
  if (window.OneChat) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = "/widget/onechat.js";
    s.dataset.preview = "true";
    s.onload = () => resolve();
    s.onerror = () => reject(new Error("The widget script could not be loaded."));
    document.head.append(s);
  });
}

export function Branding({ tid }: { tid: string }) {
  const toast = useToast();
  const { data, error, loading, reload } = useLoad<any>(() => api(`${t(tid)}/settings`), [tid]);
  const [d, setD] = useState<any>(null);
  const [lang, setLang] = useState("en");
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<{ text: string; field?: string }>({ text: "" });
  const frame = useRef<HTMLDivElement>(null);
  const preview = useRef<any>(null);
  useEffect(() => { if (data) setD(structuredClone(data.data)); }, [data]);
  const cfg = useMemo(() => {
    if (!d || !data) return null;
    const ok = /^#[0-9a-fA-F]{6}$/.test(d.brand_color);
    const brand = ok ? d.brand_color.toUpperCase() : "#A8156A";
    return { bot_name: d.bot_name || "Assistant", brand_color: brand, on_brand: onBrand(brand),
      link_color: contrast(brand, "#FFFFFF") >= 4.5 ? brand : "#16121A", position: d.widget.position, show_powered_by: d.widget.show_powered_by,
      logo_url: d.widget.logo_url, avatar_url: d.widget.avatar_url, default_language: d.default_language, welcome: d.welcome,
      suggestions: d.suggestions, ui: data.ui };
  }, [d, data]);
  useEffect(() => {
    if (!cfg || !frame.current) return;
    let gone = false;
    loadWidgetScript().then(() => {
      if (gone) return;
      if (!preview.current) preview.current = window.OneChat.preview(frame.current, cfg, lang);
      else preview.current.update(cfg, lang);
    }).catch((e) => toast(e.message, true));
    return () => { gone = true; };
  }, [cfg, lang]);
  useEffect(() => () => preview.current?.destroy(), []);
  if (error) return <ErrorNote text={error} retry={reload} />;
  if (!d || loading && !data) return <div className="card"><Skeleton lines={8} /></div>;
  const set = (path: string, v: any) => {
    const next = structuredClone(d);
    const keys = path.split(".");
    let o = next;
    keys.slice(0, -1).forEach((k) => { o[k] = o[k] ?? {}; o = o[k]; });
    o[keys[keys.length - 1]] = v;
    setD(next);
  };
  const ratioWhite = /^#[0-9a-fA-F]{6}$/.test(d.brand_color) ? contrast(d.brand_color, "#FFFFFF") : 0;
  const upload = async (kind: "logo" | "avatar", f?: File) => {
    if (!f) return;
    try {
      const r = await (await request(`${t(tid)}/settings/images/${kind}`, { raw: f, headers: { "Content-Type": "application/octet-stream" } })).json();
      set(`widget.${kind}_url`, r.url);
      toast("Image uploaded. Save to use it on your site.");
    } catch (e: any) { toast(e.message, true); }
  };
  const save = async () => {
    setSaving(true); setErr({ text: "" });
    try {
      await api(`${t(tid)}/settings`, { method: "PUT", body: { data: d, expected_version: data.version } });
      toast("Saved. Your website shows the changes within a minute."); reload();
    } catch (e: any) { setErr({ text: e.message, field: e.details?.field }); } finally { setSaving(false); }
  };
  const dirty = JSON.stringify(d) !== JSON.stringify(data.data);
  const errFor = (f: string) => (err.field === f ? err.text : undefined);
  return (
    <>
      <PageHead title="Branding" sub="How the chat looks and greets people on your website. The preview updates as you type.">
        {dirty && <span className="small muted">Unsaved changes</span>}
        <Button kind="ghost" disabled={!dirty} onClick={() => setD(structuredClone(data.data))}>Discard</Button>
        <Button kind="primary" loading={saving} disabled={!dirty} onClick={save}>Save changes</Button>
      </PageHead>
      {err.text && !err.field && <div className="note bad" role="alert" style={{ marginBottom: 16 }}><Icon name="alert" />{err.text}</div>}
      <div className="studio">
        <div className="stack">
          <div className="card"><div className="hd"><h2>Identity</h2></div><div className="bd stack">
            <Field label="Assistant name" htmlFor="b-name" error={errFor("bot_name")} hint="Shown in the chat header, and how the assistant refers to itself.">
              <input id="b-name" className="input" maxLength={60} value={d.bot_name} onChange={(e) => set("bot_name", e.target.value)} /></Field>
            <Field label="Brand colour" error={errFor("brand_color")}>
              <div className="color">
                <input type="color" aria-label="Pick brand colour" value={/^#[0-9a-fA-F]{6}$/.test(d.brand_color) ? d.brand_color : "#A8156A"} onChange={(e) => set("brand_color", e.target.value.toUpperCase())} />
                <input className="input mono" style={{ width: 120 }} aria-label="Brand colour hex" value={d.brand_color} onChange={(e) => set("brand_color", e.target.value)} />
                <div className="swatches" aria-label="Suggested colours">{SWATCHES.map((c) => <button key={c} type="button" style={{ background: c }} aria-label={c} onClick={() => set("brand_color", c)} />)}</div>
              </div>
            </Field>
            {ratioWhite > 0 && ratioWhite < 4.5 && (
              <div className="note warn"><Icon name="alert" /><div>White text on this colour has a contrast of {ratioWhite.toFixed(2)}:1, below the 4.5:1 that keeps text readable.
                The chat switches to dark text on the colour automatically{ratioWhite < 3 ? ", and links use dark text instead of your colour" : ""}.</div></div>
            )}
            <div className="grid g2">
              {(["logo", "avatar"] as const).map((k) => (
                <Field key={k} label={k === "logo" ? "Logo" : "Assistant picture"} hint="PNG, JPG or WebP, up to 512 KB.">
                  <div className="row">
                    <div className="thumb">{d.widget[`${k}_url`] ? <img src={d.widget[`${k}_url`]} alt="" /> : <Icon name="palette" />}</div>
                    <label className="btn secondary sm" style={{ cursor: "pointer" }}>Upload<input type="file" accept="image/png,image/jpeg,image/webp" hidden onChange={(e) => { upload(k, e.target.files?.[0]); e.target.value = ""; }} /></label>
                    {d.widget[`${k}_url`] && <Button size="sm" kind="ghost" onClick={() => set(`widget.${k}_url`, null)}>Remove</Button>}
                  </div>
                </Field>
              ))}
            </div>
          </div></div>
          <div className="card"><div className="hd"><h2>Greeting and suggestions</h2><Seg label="Language" value={lang} onChange={setLang} options={[["en", "English"], ["bn", "বাংলা"]]} /></div><div className="bd stack" lang={lang}>
            <Field label={lang === "bn" ? "স্বাগত বার্তা" : "Welcome message"} htmlFor="b-w" error={errFor(`welcome.${lang}`)}>
              <textarea id="b-w" className="ta" rows={3} maxLength={300} value={d.welcome[lang]} onChange={(e) => set(`welcome.${lang}`, e.target.value)} /></Field>
            <Field label={lang === "bn" ? "প্রস্তাবিত প্রশ্ন (সর্বোচ্চ ৪টি)" : "Suggested questions (up to 4)"} error={errFor(`suggestions.${lang}`)}>
              <div className="stack" style={{ gap: 8 }}>
                {[0, 1, 2, 3].map((i) => (
                  <input key={i} className="input" maxLength={80} aria-label={`Suggestion ${i + 1}`} value={d.suggestions[lang][i] || ""}
                    onChange={(e) => { const list = [...d.suggestions[lang]]; list[i] = e.target.value; set(`suggestions.${lang}`, list.slice(0, 4).filter((x, j) => x || j < i)); }} />
                ))}
              </div>
            </Field>
          </div></div>
          <div className="card"><div className="hd"><h2>Behaviour</h2></div><div className="bd stack">
            <Field label="Default language" hint="Used for the greeting until the visitor writes; replies follow the visitor's language.">
              <Seg label="Default language" value={d.default_language} onChange={(v) => set("default_language", v)} options={[["bn", "বাংলা"], ["en", "English"]]} /></Field>
            <Field label="What the assistant covers" htmlFor="b-t" hint="One or two sentences. Questions far outside this are politely declined." error={errFor(`topics.${lang}`)}>
              <textarea id="b-t" className="ta" rows={2} maxLength={500} lang={lang} value={d.topics[lang]} onChange={(e) => set(`topics.${lang}`, e.target.value)} /></Field>
            <Field label="Position on the page"><Seg label="Position" value={d.widget.position} onChange={(v) => set("widget.position", v)} options={[["bottom-right", "Bottom right"], ["bottom-left", "Bottom left"]]} /></Field>
            <Switch checked={d.widget.show_powered_by} onChange={(v) => set("widget.show_powered_by", v)} label="Show “Powered by OneChat”" />
            <Switch checked={d.cache.enabled} onChange={(v) => set("cache.enabled", v)} label="Reuse answers to repeated questions (faster, cheaper)" />
          </div></div>
          {data.history?.length > 1 && (
            <div className="card"><div className="hd"><h2>History</h2></div><div className="bd"><div className="vers">
              {data.history.map((h: any) => <div key={h.version} className="row small" style={{ justifyContent: "space-between", padding: "4px 0" }}><span>Version {h.version}</span><span className="muted">{fmtAgo(h.created_at)}{h.is_active ? " · live" : ""}</span></div>)}
            </div></div></div>
          )}
        </div>
        <div className="preview" aria-label="Preview">
          <div className="row" style={{ justifyContent: "space-between" }}><h3>Preview</h3><span className="small muted">Sample conversation, not sent anywhere</span></div>
          <div className="frame"><div ref={frame} style={{ height: "100%" }} /></div>
        </div>
      </div>
    </>
  );
}

// =========================================================================================== widget keys
export function WidgetKeys({ tid }: { tid: string }) {
  const toast = useToast();
  const { data, error, loading, reload } = useLoad<any[]>(() => api(`${t(tid)}/widget-keys`), [tid]);
  const [form, setForm] = useState<any>(null);
  const [snippet, setSnippet] = useState<any>(null);
  const [err, setErr] = useState("");
  const [saving, setSaving] = useState(false);
  const live = (data || []).filter((k) => !k.revoked_at);
  const origins = (s: string) => s.split(/[\s,]+/).map((x) => x.trim()).filter(Boolean);
  const save = async () => {
    setSaving(true); setErr("");
    try {
      const body = { name: form.name, allowed_origins: origins(form.origins) };
      const r = form.id ? await api(`${t(tid)}/widget-keys/${form.id}`, { method: "PATCH", body }) : await api(`${t(tid)}/widget-keys`, { body });
      setForm(null); toast(form.id ? "Sites updated." : "Key created."); reload();
      if (!form.id) showSnippet(r);
    } catch (e: any) { setErr(e.details?.fields?.[0]?.problem || e.message); } finally { setSaving(false); }
  };
  const showSnippet = async (k: any) => {
    try { setSnippet({ key: k, ...(await api(`${t(tid)}/widget-keys/${k.id}/snippet`)) }); } catch (e: any) { toast(e.message, true); }
  };
  return (
    <>
      <PageHead title="Website chat" sub="Put the chat on your site. Each key works only on the sites you list, so a copied snippet does nothing elsewhere.">
        <Button kind="primary" icon="plus" onClick={() => { setErr(""); setForm({ name: "", origins: "" }); }}>New key</Button>
      </PageHead>
      {error && <ErrorNote text={error} retry={reload} />}
      <div className="card">
        {!data && loading ? <Skeleton /> : live.length === 0 ? (
          <Empty icon="key" title="No website keys yet" action={<Button kind="primary" onClick={() => { setErr(""); setForm({ name: "", origins: "" }); }}>New key</Button>}>Create a key for your website, then paste one line of code before &lt;/body&gt;.</Empty>
        ) : (
          <div className="tbl-wrap"><table className="tbl">
            <thead><tr><th>Name</th><th>Public key</th><th>Allowed sites</th><th>Created</th><th /></tr></thead>
            <tbody>{live.map((k) => (
              <tr key={k.id}>
                <td style={{ fontWeight: 500 }}>{k.name}</td>
                <td className="mono">{k.public_key}</td>
                <td className="wrap">{(k.allowed_origins || []).length ? k.allowed_origins.join(", ") : <span style={{ color: "var(--danger)" }}>None yet: the chat will not load anywhere</span>}</td>
                <td className="muted">{fmtAgo(k.created_at)}</td>
                <td className="r" style={{ whiteSpace: "nowrap" }}>
                  <Button size="sm" kind="primary" onClick={() => showSnippet(k)}>Get code</Button>
                  <Button size="sm" kind="ghost" className="icon" icon="edit" aria-label={`Edit sites for ${k.name}`} onClick={() => { setErr(""); setForm({ id: k.id, name: k.name, origins: (k.allowed_origins || []).join("\n") }); }} />
                  <Button size="sm" kind="ghost" className="icon" icon="trash" aria-label={`Revoke ${k.name}`} onClick={async () => {
                    if (!confirm(`Revoke “${k.name}”? The chat stops working on its sites immediately.`)) return;
                    try { await api(`${t(tid)}/widget-keys/${k.id}`, { method: "DELETE" }); toast("Key revoked."); reload(); } catch (e: any) { toast(e.message, true); }
                  }} />
                </td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </div>
      {form && (
        <Dialog title={form.id ? "Edit allowed sites" : "New website key"} onClose={() => setForm(null)}
          footer={<><Button kind="ghost" onClick={() => setForm(null)}>Cancel</Button><Button kind="primary" loading={saving} onClick={save}>{form.id ? "Save sites" : "Create key"}</Button></>}>
          <Field label="Name" htmlFor="k-n" hint="For you, e.g. “Main website”."><input id="k-n" className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <Field label="Allowed sites" htmlFor="k-o" error={err} hint="One per line, with https://. Add each subdomain separately, e.g. https://www.example.com and https://example.com. Up to 20.">
            <textarea id="k-o" className="ta mono" rows={4} placeholder="https://www.example.com" value={form.origins} onChange={(e) => setForm({ ...form, origins: e.target.value })} /></Field>
        </Dialog>
      )}
      {snippet && (
        <Dialog title={`Add “${snippet.key.name}” to your site`} onClose={() => setSnippet(null)}
          footer={<Button kind="primary" onClick={() => setSnippet(null)}>Done</Button>}>
          <p>Paste this line just before <code>&lt;/body&gt;</code> on every page where the chat should appear.</p>
          <div className="snippet">{snippet.html}</div>
          <div className="row"><Button icon="copy" onClick={() => copyText(snippet.html, toast)}>Copy code</Button></div>
          <details><summary style={{ cursor: "pointer" }}>Open the chat from your own button</summary>
            <div className="snippet" style={{ marginTop: 8 }}>{snippet.javascript}</div></details>
          <div className="note"><Icon name="shield" /><div className="small">The key is public; that is expected. It only works on: {(snippet.key.allowed_origins || []).join(", ") || "no sites yet"}.</div></div>
        </Dialog>
      )}
    </>
  );
}

// =========================================================================================== playground
interface Turn { role: "me" | "bot"; text: string; sources?: any[]; done?: any; id?: string; error?: string; status?: string }

export function Playground({ tid, query }: { tid: string; query: URLSearchParams }) {
  const toast = useToast();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [q, setQ] = useState("");
  const [conv, setConv] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sel, setSel] = useState<number | null>(null);
  const [useCache, setUseCache] = useState(true);
  const [reranker, setReranker] = useState("default");
  const draftStyle = useMemo(() => { try { return JSON.parse(sessionStorage.getItem("oc:draft:style") || "null"); } catch { return null; } }, []);
  const [useDrafts, setUseDrafts] = useState(query.get("draft") === "1" && Boolean(draftStyle));
  const log = useRef<HTMLDivElement>(null);
  const abort = useRef<AbortController | null>(null);
  useEffect(() => { log.current?.scrollTo({ top: log.current.scrollHeight }); }, [turns]);
  const ask = async () => {
    const question = q.trim();
    if (!question || busy) return;
    setQ("");
    setBusy(true);
    const idx = turns.length + 1;
    setTurns((x) => [...x, { role: "me", text: question }, { role: "bot", text: "", status: "searching" }]);
    const patch = (p: Partial<Turn> | ((t: Turn) => Partial<Turn>)) =>
      setTurns((x) => x.map((t, i) => (i === idx ? { ...t, ...(typeof p === "function" ? p(t) : p) } : t)));
    abort.current = new AbortController();
    try {
      await sse(`${t(tid)}/playground/chat`, {
        question, conversation_id: conv, use_cache: useCache, reranker: reranker === "default" ? null : reranker,
        draft_style: useDrafts ? draftStyle : null,
      }, (ev) => {
        if (ev.type === "meta" && ev.conversation_id) setConv(ev.conversation_id);
        else if (ev.type === "status") patch({ status: ev.stage });
        else if (ev.type === "delta") patch((tt) => ({ text: tt.text + ev.text, status: undefined }));
        else if (ev.type === "sources") patch({ sources: ev.items });
        else if (ev.type === "error") patch({ error: ev.message });
        else if (ev.type === "done") { patch({ done: ev, id: ev.message_id, status: undefined }); setSel(idx); }
      }, abort.current.signal);
    } catch (e: any) {
      if (e?.name !== "AbortError") patch({ error: e.message, status: undefined });
    } finally { setBusy(false); }
  };
  const vote = async (turn: Turn, value: number) => {
    try { await api(`${t(tid)}/playground/messages/${turn.id}/feedback`, { body: { value } }); toast("Feedback saved."); } catch (e: any) { toast(e.message, true); }
  };
  const cur = sel != null ? turns[sel] : null;
  const dbg = cur?.done?.debug;
  return (
    <>
      <PageHead title="Playground" sub="Ask like a visitor and see exactly how each answer was found and how long each step took.">
        <Button icon="refresh" onClick={() => { abort.current?.abort(); setTurns([]); setConv(null); setSel(null); }}>New conversation</Button>
      </PageHead>
      <div className="grid g-side" style={{ alignItems: "start" }}>
        <div className="card" style={{ overflow: "hidden" }}>
          <div className="hd" style={{ flexWrap: "wrap" }}>
            <div className="row" style={{ gap: 18 }}>
              <Switch checked={useCache} onChange={setUseCache} label="Use cache" />
              <Switch checked={useDrafts} onChange={(v) => (draftStyle ? setUseDrafts(v) : toast("Change something in Assistant style and choose “Try unsaved changes” first."))} label="Unsaved style changes" />
            </div>
            <Seg label="Reranker" value={reranker} onChange={setReranker} options={[["default", "Plan default"], ["none", "None"], ["local", "Local"], ["hosted", "Hosted"]]} />
          </div>
          {useDrafts && <div className="note warn" style={{ margin: 12 }}><Icon name="alert" /><div className="small">Answers use your unsaved style changes and never touch the cache.</div></div>}
          <div className="chat" ref={log} aria-live="polite">
            {turns.length === 0 && <Empty icon="message" title="Ask a question">Try one in Bangla, one in English and one in Banglish, e.g. “refund kotodin lage?”</Empty>}
            {turns.map((m, i) => m.role === "me" ? (
              <div key={i} className="bub me" lang={/[ঀ-৿]/.test(m.text) ? "bn" : undefined}>{m.text}</div>
            ) : (
              <div key={i} className={`bub bot${sel === i ? " sel" : ""}`} onClick={() => m.done && setSel(i)} style={{ cursor: m.done ? "pointer" : undefined }}>
                {m.status && !m.text && <span className="muted">{m.status === "searching" ? "Searching…" : m.status === "thinking" ? "Writing…" : "Checking…"}</span>}
                <Markdown text={m.text} />
                {m.error && <div className="small" style={{ color: "var(--danger)" }}>{m.error}</div>}
                {m.done && (
                  <div className="meta">
                    <Status value={m.done.outcome} />
                    {m.done.cache ? <span className="layer hit"><Icon name="zap" size="sm" />{m.done.cache}</span> : <span className="layer">live</span>}
                    {(m.sources || []).filter((s) => s.cited).map((s) => <span key={s.id} className="layer">S{s.id} {s.title}</span>)}
                    {m.id && <>
                      <Button size="sm" kind="ghost" className="icon" aria-label="Good answer" onClick={(e: any) => { e.stopPropagation(); vote(m, 1); }}><Icon name="up" size="sm" /></Button>
                      <Button size="sm" kind="ghost" className="icon" aria-label="Bad answer" onClick={(e: any) => { e.stopPropagation(); vote(m, -1); }}><Icon name="up" size="sm" rotate={180} /></Button>
                    </>}
                  </div>
                )}
              </div>
            ))}
          </div>
          <form className="comp" onSubmit={(e) => { e.preventDefault(); ask(); }}>
            <textarea className="ta" aria-label="Question" rows={1} placeholder="Ask a question…" value={q} onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !(e.nativeEvent as any).isComposing) { e.preventDefault(); ask(); } }} />
            {busy ? <Button kind="secondary" onClick={() => abort.current?.abort()}>Stop</Button> : <Button kind="primary" type="submit" icon="send" disabled={!q.trim()}>Ask</Button>}
          </form>
        </div>
        <div className="card">
          <div className="hd"><h2>How this answer was made</h2></div>
          <div className="bd stack">
            {!dbg ? <p className="muted">Ask a question, then select an answer to see its details.</p> : <DebugPanel dbg={dbg} done={cur!.done} />}
          </div>
        </div>
      </div>
    </>
  );
}

/** Same renderer as the widget (DOM nodes, no innerHTML), so the playground shows answers as visitors see them. */
function Markdown({ text }: { text: string }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { ref.current?.replaceChildren(renderMd(text)); }, [text]);
  return <div ref={ref} className="md" lang={/[\u0980-\u09FF]/.test(text) ? "bn" : undefined} />;
}

/** Passage previews are raw chunk text; drop Markdown markers so they read as plain text. */
function plainPreview(t?: string) { return (t || "").replace(/\*\*|__|`/g, "").replace(/^#+\s*/gm, ""); }

function DebugPanel({ dbg, done }: { dbg: any; done: any }) {
  const llm = dbg.llm;
  const hits = dbg.retrieval?.hits || [];
  return (
    <>
      <div className="row"><Status value={done.outcome} />
        {done.cache ? <span className="layer hit"><Icon name="zap" size="sm" />Cache: {done.cache}</span> : <span className="layer">Live answer</span>}
        {dbg.drafts?.style && <span className="badge b-warn">Unsaved style</span>}</div>
      <div><h3 style={{ marginBottom: 8 }}>Time</h3><Waterfall timing={dbg.timing_ms || {}} cacheLayer={done.cache} /></div>
      <dl className="kv">
        <dt>Language</dt><dd>{dbg.lang?.detected || "—"} → reply in {done.reply_lang}{dbg.lang?.reused_previous ? " (kept from the last turn)" : ""}</dd>
        <dt>Intent</dt><dd>{dbg.intent || "—"}</dd>
        {dbg.followup?.resolved && <><dt>Follow-up</dt><dd>{dbg.followup.standalone}</dd></>}
        <dt>Searched for</dt><dd>{dbg.queries?.lexical || "—"}</dd>
        {dbg.entities?.length > 0 && <><dt>Codes found</dt><dd className="mono">{dbg.entities.join(", ")}</dd></>}
        {dbg.gate && <><dt>Confidence</dt><dd>{dbg.gate.decision} ({dbg.gate.rule}); best match {dbg.gate.cos1?.toFixed?.(3) ?? "—"}, thresholds {dbg.gate.tau_low}–{dbg.gate.tau_high}{dbg.gate.calibrated ? "" : " (not calibrated)"}</dd></>}
        {llm && <><dt>First text</dt><dd className="num">{fmtMs(llm.ttft_ms)}{llm.attempts > 1 ? ` · ${llm.attempts} attempts (fell back once)` : ""}</dd></>}
        {dbg.verify && <><dt>Numbers checked</dt><dd>{dbg.verify.ok ? "All supported by sources" : `Unsupported: ${(dbg.verify.unsupported || []).join(", ")}`}</dd></>}
        {dbg.cache?.policy && <><dt>Cache policy</dt><dd>{dbg.cache.policy.enabled ? `on · thresholds ${dbg.cache.policy.tau_faq} / ${dbg.cache.policy.tau_l2}` : "off"}{dbg.cache.bypass ? ` · skipped: ${dbg.cache.bypass}` : ""}</dd></>}
      </dl>
      {hits.length > 0 && (
        <div><h3 style={{ marginBottom: 8 }}>Passages found ({hits.length}){dbg.retrieval.reranker ? ` · reranker ${dbg.retrieval.reranker}` : ""}</h3>
          <div className="hits">{hits.slice(0, 8).map((h: any, i: number) => (
            <div key={h.chunk_id || i} className="hit">
              <div className="t"><span>{h.doc}{h.section ? ` · ${h.section}` : ""}{h.page ? ` · p.${h.page}` : ""}</span>
                <span className="num faint">cos {h.cos ?? "—"}{h.rerank != null ? ` · rr ${h.rerank}` : ""}</span></div>
              <p lang={/[ঀ-৿]/.test(h.preview || "") ? "bn" : undefined}>{plainPreview(h.preview)}</p>
            </div>
          ))}</div>
        </div>
      )}
    </>
  );
}

export { Dialog };
