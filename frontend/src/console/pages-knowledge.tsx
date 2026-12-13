import { useEffect, useRef, useState } from "react";
import { api, download, getToken, t } from "./api";
import { LatencyChart, Sparkline, VolumeChart } from "./charts";
import {
  Button, Dialog, Empty, ErrorNote, Field, Icon, Ring, Seg, Skeleton, Status, Switch, copyText,
  fmtAgo, fmtBytes, fmtInt, fmtMs, fmtPct, useLoad, useToast,
} from "./ui";

export function PageHead({ title, sub, children }: any) {
  return (
    <div className="ph">
      <div><h1>{title}</h1>{sub && <p>{sub}</p>}</div>
      {children && <div className="acts">{children}</div>}
    </div>
  );
}

// =========================================================================================== overview
export function Overview({ tid, go }: { tid: string; go: (h: string) => void }) {
  const [days, setDays] = useState("30");
  const [channel, setChannel] = useState("widget");
  const { data, error, loading, reload } = useLoad(() => api(`${t(tid)}/analytics?days=${days}&channel=${channel}`), [tid, days, channel]);
  const s = data?.series || [];
  const tot = data?.totals;
  return (
    <>
      <PageHead title="Overview" sub="How your assistant is doing: what people ask, what it could not answer, how fast it replies and how people rate it.">
        <Seg label="Channel" value={channel} onChange={setChannel} options={[["widget", "Website"], ["playground", "Playground"], ["all", "All"]]} />
        <Seg label="Period" value={days} onChange={setDays} options={[["7", "7 days"], ["30", "30 days"], ["90", "90 days"]]} />
      </PageHead>
      {error && <ErrorNote text={error} retry={reload} />}
      {!data && loading ? <div className="card"><Skeleton lines={6} /></div> : data && (
        <div className="stack">
          <div className="stats" aria-label="Totals">
            <div className="stat"><span className="lbl">Questions</span><span className="val num">{fmtInt(tot.answers)}</span>
              <span className="sub">{data.quota.used_this_month != null ? `${fmtInt(data.quota.used_this_month)} this month (plan count)` : " "}</span>
              <Sparkline values={s.map((d: any) => d.answers)} label="Questions per day" /></div>
            <div className="stat"><span className="lbl">Answered</span><span className="val num">{fmtPct(tot.answer_rate)}</span>
              <span className="sub">{fmtInt(tot.unanswered)} could not be answered</span>
              <Sparkline values={s.map((d: any) => (d.answers ? d.answered / d.answers : 0))} label="Answer rate per day" /></div>
            <div className="stat"><span className="lbl">From cache</span><span className="val num">{fmtPct(tot.cache_hit_rate)}</span>
              <span className="sub">{fmtInt(tot.cache_hits)} instant answers</span>
              <Sparkline values={s.map((d: any) => d.cache_hits)} label="Cache answers per day" /></div>
            <div className="stat"><span className="lbl">Answer time, 95th pct</span><span className="val num">{fmtMs(data.latency.live_p95)}</span>
              <span className="sub">first words {fmtMs(data.latency.first_p95)} · cached {fmtMs(data.latency.cached_p95)}</span>
              <Sparkline values={s.map((d: any) => d.p95_ms || 0)} label="95th percentile answer time per day" /></div>
            <div className="stat"><span className="lbl">Rated helpful</span><span className="val num">{fmtPct(tot.satisfaction)}</span>
              <span className="sub">{tot.thumbs_up + tot.thumbs_down ? `${fmtInt(tot.thumbs_up)} of ${fmtInt(tot.thumbs_up + tot.thumbs_down)} ratings` : "no ratings yet"}</span>
              <Sparkline values={s.map((d: any) => d.thumbs_up)} label="Helpful ratings per day" /></div>
          </div>
          {tot.answers === 0 ? (
            <div className="card"><Empty icon="message" title="No questions yet"
              action={<div className="row"><Button kind="primary" onClick={() => go("widget")}>Get the website code</Button><Button onClick={() => go("playground")}>Try the playground</Button></div>}>
              Add the chat to your website, or ask a few questions in the playground. Numbers appear here as people use it.
            </Empty></div>
          ) : (
            <div className="grid g2">
              <div className="card">
                <div className="hd"><div><h2>Questions per day</h2></div>
                  <div className="legend"><span><i style={{ background: "var(--viz-1)" }} />Answered</span><span><i style={{ background: "var(--viz-2)" }} />Not answered</span></div></div>
                <div className="bd"><VolumeChart series={s} /></div>
              </div>
              <div className="card">
                <div className="hd"><div><h2>Answer time</h2></div>
                  <div className="legend"><span><i style={{ background: "var(--viz-1)" }} />Median</span><span><i style={{ background: "var(--viz-2)" }} />95th percentile</span></div></div>
                <div className="bd"><LatencyChart series={s} /></div>
              </div>
            </div>
          )}
          <div className="grid g2">
            <div className="card">
              <div className="hd"><div><h2>Not answered</h2><p>Questions the assistant could not answer from your content. Add an FAQ or a document to cover them.</p></div></div>
              <div className="bd flush">
                {data.unanswered.length === 0 ? <Empty icon="check" title="Nothing unanswered">Every question in this period had an answer.</Empty> : (
                  <div className="tbl-wrap"><table className="tbl">
                    <thead><tr><th>Question</th><th className="r">Times</th><th>Last asked</th><th /></tr></thead>
                    <tbody>{data.unanswered.map((q: any) => (
                      <tr key={q.question}><td className="wrap" lang={q.lang === "bn" ? "bn" : undefined}>{q.question}</td><td className="r num">{q.count}</td>
                        <td className="muted">{fmtAgo(q.last_asked)}</td>
                        <td className="r"><Button size="sm" icon="plus" onClick={() => go(`faqs?q=${encodeURIComponent(q.question)}&lang=${q.lang || "en"}`)}>Add FAQ</Button></td></tr>
                    ))}</tbody>
                  </table></div>
                )}
              </div>
            </div>
            <div className="card">
              <div className="hd"><div><h2>Most asked</h2><p>The same question in different wording counts separately.</p></div></div>
              <div className="bd flush">
                {data.top_questions.length === 0 ? <Empty icon="message" title="No questions yet" /> : (
                  <div className="tbl-wrap"><table className="tbl">
                    <thead><tr><th>Question</th><th className="r">Times</th><th>Usually</th></tr></thead>
                    <tbody>{data.top_questions.map((q: any) => (
                      <tr key={q.question}><td className="wrap">{q.question}</td><td className="r num">{q.count}</td><td><Status value={q.outcome} /></td></tr>
                    ))}</tbody>
                  </table></div>
                )}
              </div>
              {data.languages.length > 0 && (
                <div className="bd" style={{ borderTop: "1px solid var(--line-subtle)" }}>
                  <h3 style={{ marginBottom: 8 }}>Reply language</h3>
                  {(() => {
                    const total = data.languages.reduce((a: number, l: any) => a + l.count, 0) || 1;
                    return data.languages.map((l: any) => (
                      <div key={l.lang} className="row" style={{ marginBottom: 6, flexWrap: "nowrap" }}>
                        <span style={{ width: 70 }}>{({ bn: "Bangla", en: "English" } as any)[l.lang] || l.lang}</span>
                        <div className="bar-h" style={{ flex: 1 }}><i style={{ width: `${(l.count / total) * 100}%` }} /></div>
                        <span className="num muted" style={{ width: 48, textAlign: "right" }}>{fmtPct(l.count / total)}</span>
                      </div>
                    ));
                  })()}
                </div>
              )}
            </div>
          </div>
          <details className="card"><summary className="bd" style={{ cursor: "pointer" }}>Daily numbers as a table</summary>
            <div className="tbl-wrap"><table className="tbl">
              <thead><tr><th>Day</th><th className="r">Questions</th><th className="r">Answered</th><th className="r">Not answered</th><th className="r">Errors/limits</th><th className="r">Cache</th><th className="r">Median</th><th className="r">95th pct</th><th className="r">Helpful</th></tr></thead>
              <tbody>{[...s].reverse().map((d: any) => (
                <tr key={d.day}><td>{d.day}</td><td className="r num">{d.answers}</td><td className="r num">{d.answered}</td><td className="r num">{d.unanswered}</td>
                  <td className="r num">{d.errors}</td><td className="r num">{d.cache_hits}</td><td className="r num">{fmtMs(d.p50_ms)}</td><td className="r num">{fmtMs(d.p95_ms)}</td>
                  <td className="r num">{d.thumbs_up}</td></tr>
              ))}</tbody>
            </table></div>
          </details>
        </div>
      )}
    </>
  );
}

// =========================================================================================== documents
const ACCEPT = ".pdf,.docx,.doc,.pptx,.xlsx,.xls,.csv,.txt,.md,.html,.htm,.odt,.rtf,.png,.jpg,.jpeg,.webp";
const BUSY = ["queued", "parsing", "chunking", "embedding", "indexing", "deleting"];

export function Documents({ tid }: { tid: string }) {
  const toast = useToast();
  const { data: response, error, loading, reload } = useLoad<any>(
  () => api(`${t(tid)}/documents`),
  [tid]
);
  const data: any[] | undefined =
    response == null
      ? undefined
      : Array.isArray(response)
        ? response
        : Array.isArray(response.items)
          ? response.items
          : [];
  const [uploads, setUploads] = useState<{ name: string; pct: number; error?: string }[]>([]);
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const busy = (data || []).some((d) => BUSY.includes(d.status));
  useEffect(() => {
    if (!busy) return;
    const id = setInterval(reload, 2500);
    return () => clearInterval(id);
  }, [busy, reload]);

  const send = (file: File) => new Promise<void>((resolve) => {
    // XHR for upload progress (fetch has no upload progress events)
    const x = new XMLHttpRequest();
    const idx = { name: file.name };
    setUploads((u) => [...u, { name: file.name, pct: 0 }]);
    const set = (patch: any) => setUploads((u) => u.map((e) => (e.name === idx.name ? { ...e, ...patch } : e)));
    x.open("POST", `${t(tid)}/documents?filename=${encodeURIComponent(file.name)}`);
    x.setRequestHeader("Content-Type", "application/octet-stream");
    const tok = getToken();
    if (tok) x.setRequestHeader("Authorization", `Bearer ${tok}`);
    x.upload.onprogress = (e) => e.lengthComputable && set({ pct: (e.loaded / e.total) * 100 });
    x.onload = () => {
      if (x.status >= 200 && x.status < 300) { setUploads((u) => u.filter((e) => e.name !== idx.name)); reload(); }
      else {
        let msg = "Upload failed.";
        try { msg = JSON.parse(x.responseText).error.message; } catch { /* keep */ }
        set({ error: msg });
      }
      resolve();
    };
    x.onerror = () => { set({ error: "Network error. Check your connection and try again." }); resolve(); };
    x.send(file);
  });
  const pick = async (files: FileList | null) => { for (const f of Array.from(files || [])) await send(f); };
  const remove = async (d: any) => {
    if (!confirm(`Delete “${d.title || d.original_filename}”? The assistant stops using it right away.`)) return;
    try { await api(`${t(tid)}/documents/${d.id}`, { method: "DELETE" }); toast("Document deleted."); reload(); }
    catch (e: any) { toast(e.message, true); }
  };
  const reindex = async (d: any) => {
    try { await api(`${t(tid)}/documents/${d.id}/reindex`, { method: "POST" }); toast("Reprocessing started."); reload(); }
    catch (e: any) { toast(e.message, true); }
  };
  return (
    <>
      <PageHead title="Documents" sub="Files the assistant answers from. PDFs, Word, PowerPoint, Excel, text and scanned images (read with OCR), in Bangla or English.">
        <ExportButton tid={tid} />
      </PageHead>
      <div className="stack">
        <div className={`drop${over ? " over" : ""}`} role="button" tabIndex={0} aria-label="Upload files"
          onClick={() => input.current?.click()} onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current?.click()}
          onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); pick(e.dataTransfer.files); }}>
          <Icon name="upload" size="lg" />
          <div><b>Drop files here</b> or choose files</div>
          <div className="small">Up to 50 MB each. Scanned pages take longer.</div>
          <input ref={input} type="file" multiple accept={ACCEPT} hidden onChange={(e) => { pick(e.target.files); e.target.value = ""; }} />
        </div>
        {uploads.length > 0 && (
          <div className="card"><div className="bd">{uploads.map((u) => (
            <div key={u.name} className="row" style={{ flexWrap: "nowrap", padding: "6px 0" }}>
              {u.error ? <Icon name="alert" /> : <Ring value={u.pct} />}
              <div style={{ flex: 1 }}><div style={{ fontWeight: 500 }}>{u.name}</div>
                <div className={`small ${u.error ? "" : "muted"}`} style={u.error ? { color: "var(--danger)" } : undefined}>{u.error || `Uploading… ${Math.round(u.pct)}%`}</div></div>
              {u.error && <Button size="sm" kind="ghost" onClick={() => setUploads((x) => x.filter((e) => e.name !== u.name))}>Dismiss</Button>}
            </div>
          ))}</div></div>
        )}
        {error && <ErrorNote text={error} retry={reload} />}
        <div className="card">
          {!data && loading ? <Skeleton /> : (data || []).length === 0 ? (
            <Empty icon="file" title="No documents yet">Upload your help pages, policies, price lists or product sheets. The assistant answers only from what you add.</Empty>
          ) : (
            <div className="tbl-wrap"><table className="tbl">
              <thead><tr><th>Name</th><th>Status</th><th className="r">Size</th><th className="r">Pages</th><th className="r">Passages</th><th>Language</th><th>Updated</th><th /></tr></thead>
              <tbody>{data!.map((d) => (
                <tr key={d.id}>
                  <td className="clip" title={d.original_filename || d.title}><div style={{ fontWeight: 500 }}>{d.title || d.original_filename}</div>
                    {d.status === "failed" && d.status_reason && <div className="small" style={{ color: "var(--danger)" }}>{d.status_reason}</div>}
                    {d.source_type === "web" && <div className="small muted">From a website</div>}</td>
                  <td><Status value={d.status} />{BUSY.includes(d.status) && d.progress != null && <span className="small muted"> {Math.round(d.progress)}%</span>}</td>
                  <td className="r num">{fmtBytes(d.size_bytes)}</td><td className="r num">{d.page_count ?? "—"}</td><td className="r num">{d.chunk_count ?? "—"}</td>
                  <td>{(d.languages || []).map((l: string) => ({ bn: "Bangla", en: "English" } as any)[l] || l).join(", ") || "—"}</td>
                  <td className="muted">{fmtAgo(d.updated_at)}</td>
                  <td className="r" style={{ whiteSpace: "nowrap" }}>
                    {(d.status === "failed" || d.status === "ready") && <Button size="sm" kind="ghost" className="icon" icon="refresh" aria-label={`Reprocess ${d.title}`} title="Reprocess" onClick={() => reindex(d)} />}
                    <Button size="sm" kind="ghost" className="icon" icon="trash" aria-label={`Delete ${d.title}`} title="Delete" onClick={() => remove(d)} />
                  </td>
                </tr>
              ))}</tbody>
            </table></div>
          )}
        </div>
      </div>
    </>
  );
}

function ExportButton({ tid }: { tid: string }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  return (
    <Button icon="download" loading={busy} title="Everything this workspace stored: documents, FAQs, settings, conversations" onClick={async () => {
      setBusy(true);
      try { await download(`${t(tid)}/export`, "onechat-export.zip"); toast("Export downloaded."); } catch (e: any) { toast(e.message, true); } finally { setBusy(false); }
    }}>Export all data</Button>
  );
}

// =========================================================================================== web sources
export function WebSources({ tid }: { tid: string }) {
  const toast = useToast();
  const { data, error, loading, reload } = useLoad<any[]>(() => api(`${t(tid)}/web-sources`), [tid]);
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState({ root_url: "", include: "", exclude: "", max_depth: 3 });
  const [err, setErr] = useState("");
  const [saving, setSaving] = useState(false);
  const running = (data || []).some((s) => s.last_status === "running");
  useEffect(() => { if (!running) return; const id = setInterval(reload, 3000); return () => clearInterval(id); }, [running, reload]);
  const lines = (s: string) => s.split("\n").map((x) => x.trim()).filter(Boolean);
  const add = async () => {
    setSaving(true); setErr("");
    try {
      await api(`${t(tid)}/web-sources`, { body: { root_url: form.root_url, include_patterns: lines(form.include), exclude_patterns: lines(form.exclude), max_depth: form.max_depth } });
      setAdding(false); setForm({ root_url: "", include: "", exclude: "", max_depth: 3 }); toast("Website added. The first crawl has started."); reload();
    } catch (e: any) { setErr(e.message); } finally { setSaving(false); }
  };
  const act = async (fn: () => Promise<any>, ok: string) => { try { await fn(); toast(ok); reload(); } catch (e: any) { toast(e.message, true); } };
  return (
    <>
      <PageHead title="Websites" sub="Pages OneChat reads from your own site and keeps up to date. Only pages on the domain you add are read.">
        <Button kind="primary" icon="plus" onClick={() => setAdding(true)}>Add website</Button>
      </PageHead>
      {error && <ErrorNote text={error} retry={reload} />}
      <div className="card">
        {!data && loading ? <Skeleton /> : (data || []).length === 0 ? (
          <Empty icon="globe" title="No websites yet" action={<Button kind="primary" onClick={() => setAdding(true)}>Add website</Button>}>Add your help centre or product pages. New and changed pages are picked up on every crawl.</Empty>
        ) : (
          <div className="tbl-wrap"><table className="tbl">
            <thead><tr><th>Start page</th><th>Last crawl</th><th className="r">Pages read</th><th>Next crawl</th><th>Enabled</th><th /></tr></thead>
            <tbody>{data!.map((s) => (
              <tr key={s.id}>
                <td className="clip"><a href={s.root_url} target="_blank" rel="noreferrer">{s.root_url}</a>
                  {s.last_error && <div className="small" style={{ color: "var(--danger)" }}>{s.last_error}</div>}</td>
                <td><Status value={s.last_status || "queued"} /> <span className="small muted">{fmtAgo(s.last_crawl_at)}</span></td>
                <td className="r num">{fmtInt(s.pages_indexed)} <span className="faint">/ {fmtInt(s.pages_seen)}</span></td>
                <td className="muted">{s.next_crawl_at ? new Date(s.next_crawl_at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : "—"}</td>
                <td><Switch checked={s.is_enabled} label={s.is_enabled ? "On" : "Off"} onChange={(v) => act(() => api(`${t(tid)}/web-sources/${s.id}`, { method: "PATCH", body: { is_enabled: v } }), v ? "Crawling resumed." : "Crawling paused.")} /></td>
                <td className="r" style={{ whiteSpace: "nowrap" }}>
                  <Button size="sm" onClick={() => act(() => api(`${t(tid)}/web-sources/${s.id}/crawl`, { method: "POST" }), "Crawl started.")}>Crawl now</Button>
                  <Button size="sm" kind="ghost" className="icon" icon="trash" aria-label="Remove website" onClick={() => confirm("Remove this website and the pages read from it?") && act(() => api(`${t(tid)}/web-sources/${s.id}`, { method: "DELETE" }), "Website removed.")} />
                </td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </div>
      {adding && (
        <Dialog title="Add website" onClose={() => setAdding(false)}
          footer={<><Button kind="ghost" onClick={() => setAdding(false)}>Cancel</Button><Button kind="primary" loading={saving} onClick={add}>Add and crawl</Button></>}>
          <Field label="Start page" htmlFor="ws-url" hint="We follow links from here, staying on this domain." error={err}>
            <input id="ws-url" className="input" type="url" placeholder="https://help.example.com" value={form.root_url} onChange={(e) => setForm({ ...form, root_url: e.target.value })} />
          </Field>
          <div className="grid g2">
            <Field label="Only paths matching (optional)" htmlFor="ws-in" hint="One per line, e.g. /help/*">
              <textarea id="ws-in" className="ta" rows={3} value={form.include} onChange={(e) => setForm({ ...form, include: e.target.value })} /></Field>
            <Field label="Skip paths matching (optional)" htmlFor="ws-ex" hint="One per line, e.g. /blog/*">
              <textarea id="ws-ex" className="ta" rows={3} value={form.exclude} onChange={(e) => setForm({ ...form, exclude: e.target.value })} /></Field>
          </div>
          <Field label="Link depth" htmlFor="ws-d" hint="How many clicks away from the start page to follow (0–10).">
            <input id="ws-d" className="input" type="number" min={0} max={10} style={{ width: 100 }} value={form.max_depth} onChange={(e) => setForm({ ...form, max_depth: Number(e.target.value) })} />
          </Field>
        </Dialog>
      )}
    </>
  );
}

// =========================================================================================== FAQs
const blankFaq = { question_en: "", answer_en: "", question_bn: "", answer_bn: "", aliases: "", translate_missing: true, is_enabled: true };

export function Faqs({ tid, query }: { tid: string; query: URLSearchParams }) {
  const toast = useToast();
  const { data, error, loading, reload } = useLoad<any[]>(() => api(`${t(tid)}/faqs`), [tid]);
  const [edit, setEdit] = useState<any>(null);
  const [err, setErr] = useState<{ text: string; field?: string }>({ text: "" });
  const [saving, setSaving] = useState(false);
  const [filter, setFilter] = useState("");
  const csv = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const q = query.get("q");
    if (q) setEdit({ ...blankFaq, [query.get("lang") === "bn" ? "question_bn" : "question_en"]: q });
  }, [query.toString()]);
  const save = async () => {
    setSaving(true); setErr({ text: "" });
    const body: any = { question_en: edit.question_en || null, answer_en: edit.answer_en || null, question_bn: edit.question_bn || null,
      answer_bn: edit.answer_bn || null, aliases: String(edit.aliases || "").split("|").map((s: string) => s.trim()).filter(Boolean),
      translate_missing: edit.translate_missing, is_enabled: edit.is_enabled };
    try {
      if (edit.id) await api(`${t(tid)}/faqs/${edit.id}`, { method: "PATCH", body });
      else await api(`${t(tid)}/faqs`, { body });
      setEdit(null); toast(edit.id ? "FAQ saved." : "FAQ added. It answers instantly from now on."); reload();
    } catch (e: any) { setErr({ text: e.message, field: e.details?.field }); } finally { setSaving(false); }
  };
  const importCsv = async (f: File | undefined) => {
    if (!f) return;
    try {
      const r = await api(`${t(tid)}/faqs/import`, { raw: await f.text(), headers: { "Content-Type": "text/csv" } });
      toast(`Imported ${r.created} FAQs${r.errors?.length ? `; ${r.errors.length} rows skipped` : ""}.`, Boolean(r.errors?.length)); reload();
    } catch (e: any) { toast(e.message, true); }
  };
  const rows = (data || []).filter((f) => !filter || JSON.stringify([f.question_en, f.question_bn, f.answer_en, f.answer_bn]).toLowerCase().includes(filter.toLowerCase()));
  return (
    <>
      <PageHead title="FAQs" sub="Exact answers for common questions. They are used word for word and answer instantly, in Bangla and English.">
        <Button icon="upload" onClick={() => csv.current?.click()}>Import CSV</Button>
        <Button kind="primary" icon="plus" onClick={() => setEdit({ ...blankFaq })}>Add FAQ</Button>
        <input ref={csv} type="file" accept=".csv,text/csv" hidden onChange={(e) => { importCsv(e.target.files?.[0]); e.target.value = ""; }} />
      </PageHead>
      {error && <ErrorNote text={error} retry={reload} />}
      <div className="card">
        {(data || []).length > 6 && <div className="hd"><input className="input" style={{ maxWidth: 320 }} placeholder="Search FAQs" aria-label="Search FAQs" value={filter} onChange={(e) => setFilter(e.target.value)} /></div>}
        {!data && loading ? <Skeleton /> : (data || []).length === 0 ? (
          <Empty icon="zap" title="No FAQs yet" action={<Button kind="primary" onClick={() => setEdit({ ...blankFaq })}>Add FAQ</Button>}>
            CSV columns: question_en, answer_en, question_bn, answer_bn, aliases (separate aliases with |).
          </Empty>
        ) : (
          <div className="tbl-wrap"><table className="tbl">
            <thead><tr><th>English</th><th>বাংলা</th><th>Source</th><th>On</th><th /></tr></thead>
            <tbody>{rows.map((f) => (
              <tr key={f.id}>
                <td className="wrap"><div style={{ fontWeight: 500 }}>{f.question_en || <span className="faint">—</span>}</div><div className="small muted">{(f.answer_en || "").slice(0, 140)}</div></td>
                <td className="wrap" lang="bn"><div style={{ fontWeight: 500 }}>{f.question_bn || <span className="faint">—</span>}</div><div className="small muted">{(f.answer_bn || "").slice(0, 140)}</div></td>
                <td>{f.translated_from ? <span className="badge b-info plain" title="Filled in by machine translation; check it.">Translated from {f.translated_from === "bn" ? "Bangla" : "English"}</span> : <span className="small muted">{f.source || "manual"}</span>}</td>
                <td>{f.is_enabled ? <Icon name="check" size="sm" /> : <span className="faint">off</span>}</td>
                <td className="r" style={{ whiteSpace: "nowrap" }}>
                  <Button size="sm" kind="ghost" className="icon" icon="edit" aria-label="Edit FAQ" onClick={() => setEdit({ ...f, aliases: (f.aliases || []).join(" | "), translate_missing: false })} />
                  <Button size="sm" kind="ghost" className="icon" icon="trash" aria-label="Delete FAQ" onClick={async () => {
                    if (!confirm("Delete this FAQ?")) return;
                    try { await api(`${t(tid)}/faqs/${f.id}`, { method: "DELETE" }); toast("FAQ deleted."); reload(); } catch (e: any) { toast(e.message, true); }
                  }} />
                </td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </div>
      {edit && (
        <Dialog title={edit.id ? "Edit FAQ" : "Add FAQ"} onClose={() => setEdit(null)}
          footer={<><Button kind="ghost" onClick={() => setEdit(null)}>Cancel</Button><Button kind="primary" loading={saving} onClick={save}>{edit.id ? "Save FAQ" : "Add FAQ"}</Button></>}>
          {err.text && <div className="note bad" role="alert"><Icon name="alert" />{err.text}</div>}
          <div className="grid g2">
            <div className="stack">
              <Field label="Question (English)" htmlFor="fq-qe"><input id="fq-qe" className={`input${err.field === "question_en" ? " err" : ""}`} value={edit.question_en || ""} onChange={(e) => setEdit({ ...edit, question_en: e.target.value })} /></Field>
              <Field label="Answer (English)" htmlFor="fq-ae"><textarea id="fq-ae" className="ta" rows={5} value={edit.answer_en || ""} onChange={(e) => setEdit({ ...edit, answer_en: e.target.value })} /></Field>
            </div>
            <div className="stack" lang="bn">
              <Field label="প্রশ্ন (বাংলা)" htmlFor="fq-qb"><input id="fq-qb" className={`input${err.field === "question_bn" ? " err" : ""}`} value={edit.question_bn || ""} onChange={(e) => setEdit({ ...edit, question_bn: e.target.value })} /></Field>
              <Field label="উত্তর (বাংলা)" htmlFor="fq-ab"><textarea id="fq-ab" className="ta" rows={5} value={edit.answer_bn || ""} onChange={(e) => setEdit({ ...edit, answer_bn: e.target.value })} /></Field>
            </div>
          </div>
          <Field label="Other ways people ask (optional)" htmlFor="fq-al" hint="Separate with |, e.g. trial | free plan | ফ্রি ট্রায়াল">
            <input id="fq-al" className="input" value={edit.aliases} onChange={(e) => setEdit({ ...edit, aliases: e.target.value })} /></Field>
          <div className="row" style={{ gap: 24 }}>
            <Switch checked={edit.translate_missing} onChange={(v) => setEdit({ ...edit, translate_missing: v })} label="Translate the missing language for me" />
            <Switch checked={edit.is_enabled} onChange={(v) => setEdit({ ...edit, is_enabled: v })} label="Use this FAQ" />
          </div>
        </Dialog>
      )}
    </>
  );
}

export { copyText };
