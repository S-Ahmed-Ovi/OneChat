/** Platform administration (Phase 6): health and cost, workspaces and approvals, users, providers and keys,
 * models, plans, audit log. Only shown to platform admins; every call goes to /v1/platform/*. */
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, download } from "./api";
import { Sparkline, VolumeChart } from "./charts";
import { PageHead } from "./pages-knowledge";
import {
  Button, Dialog, Drawer, Empty, ErrorNote, Field, Icon, Seg, Skeleton, Status, Switch, fmtAgo, fmtBytes, fmtInt, fmtMs,
  fmtPct, fmtUsd, useLoad, useToast,
} from "./ui";

const P = "/v1/platform";
const usd = (micros: number) => fmtUsd((micros || 0) / 1e6);

function useDebounced<T>(value: T, ms = 250): T {
  const [v, setV] = useState(value);
  useEffect(() => { const id = setTimeout(() => setV(value), ms); return () => clearTimeout(id); }, [value, ms]);
  return v;
}

function SearchBox({ value, onChange, label }: { value: string; onChange: (v: string) => void; label: string }) {
  return (
    <div className="search"><Icon name="search" size="sm" />
      <input className="input" type="search" aria-label={label} placeholder={label} value={value} onChange={(e) => onChange(e.target.value)} />
    </div>
  );
}

/** Saved filter combinations per table, kept in this browser. */
function useSavedViews(table: string) {
  const key = `oc:views:${table}`;
  const [views, setViews] = useState<{ name: string; filters: any }[]>(() => { try { return JSON.parse(localStorage.getItem(key) || "[]"); } catch { return []; } });
  const persist = (v: any[]) => { setViews(v); try { localStorage.setItem(key, JSON.stringify(v)); } catch { /* storage blocked */ } };
  return {
    views,
    save: (name: string, filters: any) => persist([...views.filter((v) => v.name !== name), { name, filters }]),
    remove: (name: string) => persist(views.filter((v) => v.name !== name)),
  };
}

function SavedViews({ store, current, apply }: { store: ReturnType<typeof useSavedViews>; current: any; apply: (f: any) => void }) {
  const same = (f: any) => JSON.stringify(f) === JSON.stringify(current);
  return (
    <div className="views" aria-label="Saved views">
      {store.views.map((v) => (
        <span key={v.name} className="chip" aria-current={same(v.filters)}>
          <button type="button" onClick={() => apply(v.filters)}>{v.name}</button>
          <button type="button" aria-label={`Delete view ${v.name}`} onClick={() => store.remove(v.name)}><Icon name="x" size="sm" /></button>
        </span>
      ))}
      <Button size="sm" kind="ghost" icon="plus" onClick={() => { const n = prompt("Name this view"); if (n?.trim()) store.save(n.trim().slice(0, 40), current); }}>Save view</Button>
    </div>
  );
}

// =========================================================================================== health & cost
export function AdminOverview({ go }: { go: (h: string) => void }) {
  const [days, setDays] = useState("30");
  const a = useLoad<any>(() => api(`${P}/analytics?days=${days}`), [days]);
  const h = useLoad<any>(() => api(`${P}/health/components`), []);
  const d = a.data;
  const t = d?.totals;
  const s = d?.series || [];
  const pending = d?.tenants_by_status?.pending || 0;
  return (
    <>
      <PageHead title="Platform" sub="Every workspace together: traffic, answer quality, model spend and the health of the services behind them.">
        <Seg label="Period" value={days} onChange={setDays} options={[["7", "7 days"], ["30", "30 days"], ["90", "90 days"]]} />
      </PageHead>
      {a.error && <ErrorNote text={a.error} retry={a.reload} />}
      <div className="stack">
        {pending > 0 && (
          <div className="note warn"><Icon name="inbox" /><div style={{ flex: 1 }}><b>{pending} workspace{pending === 1 ? "" : "s"} waiting for approval.</b> Owners cannot use OneChat until you approve them.</div>
            <Button size="sm" kind="primary" onClick={() => go("admin/workspaces?status=pending")}>Review</Button></div>
        )}
        <div className="card"><div className="hd"><h2>Services</h2>
          {h.data?.shards && <span className="small muted">Search shards {h.data.shards.used ?? "?"} of {h.data.shards.usable} usable</span>}</div>
          <div className="bd">{h.error ? <ErrorNote text={h.error} retry={h.reload} /> : !h.data ? <Skeleton lines={1} /> : (
            <div className="health">{Object.entries(h.data.components).map(([name, c]: any) => (
              <span key={name} className={`badge ${c.ok ? "b-ok" : "b-bad"}`} title={c.error || ""}>{name}{c.ok ? "" : ` · ${c.error || "down"}`}</span>
            ))}</div>
          )}</div></div>
        {!d ? <div className="card"><Skeleton lines={6} /></div> : (
          <>
            <div className="stats">
              <div className="stat"><span className="lbl">Questions</span><span className="val num">{fmtInt(t.answers)}</span>
                <span className="sub">peak {t.peak_active_tenants} active workspaces a day</span><Sparkline values={s.map((x: any) => x.answers)} label="Questions per day" /></div>
              <div className="stat"><span className="lbl">Answered</span><span className="val num">{fmtPct(t.answer_rate)}</span>
                <span className="sub">{fmtInt(t.limited)} refused by limits</span><Sparkline values={s.map((x: any) => (x.answers ? x.answered / x.answers : 0))} label="Answer rate per day" /></div>
              <div className="stat"><span className="lbl">From cache</span><span className="val num">{fmtPct(t.cache_hit_rate)}</span>
                <span className="sub">{fmtInt(t.cache_hits)} without a model call</span><Sparkline values={s.map((x: any) => x.cache_hits)} label="Cache answers per day" /></div>
              <div className="stat"><span className="lbl">Model spend</span><span className="val num">{usd(t.cost_micros)}</span>
                <span className="sub">{fmtInt(t.llm_calls)} model calls · from the usage ledger</span><Sparkline values={s.map((x: any) => x.cost_micros)} label="Spend per day" /></div>
              <div className="stat"><span className="lbl">Model errors</span><span className="val num">{fmtPct(t.llm_error_rate, 1)}</span>
                <span className="sub">{fmtInt(t.llm_errors)} failed calls · {fmtInt(t.signups)} sign-ups</span><Sparkline values={s.map((x: any) => x.llm_errors)} label="Model errors per day" /></div>
            </div>
            <div className="grid g2">
              <div className="card"><div className="hd"><h2>Questions per day</h2>
                <div className="legend"><span><i style={{ background: "var(--viz-1)" }} />Answered</span><span><i style={{ background: "var(--viz-2)" }} />Not answered</span></div></div>
                <div className="bd">{t.answers ? <VolumeChart series={s} /> : <Empty icon="message" title="No questions in this period" />}</div></div>
              <div className="card"><div className="hd"><h2>Spend by provider</h2><span className="badge b-neutral plain" title="Computed from token counts and the price list, not from provider invoices">Estimated</span></div>
                <div className="bd flush"><div className="tbl-wrap"><table className="tbl">
                  <thead><tr><th>Provider</th><th className="r">Calls</th><th className="r">Errors</th><th className="r">95th pct</th><th className="r">Spend</th></tr></thead>
                  <tbody>{d.providers.map((p: any) => (
                    <tr key={p.provider_id}><td><b>{p.name}</b> <span className="faint small">{p.kind}</span></td><td className="r num">{fmtInt(p.calls)}</td>
                      <td className="r num">{p.errors ? <span style={{ color: "var(--danger)" }}>{fmtInt(p.errors)}</span> : 0}</td>
                      <td className="r num">{fmtMs(p.p95_ms)}</td><td className="r num">{usd(p.cost_micros)}</td></tr>
                  ))}</tbody>
                </table></div></div></div>
            </div>
            <div className="card"><div className="hd"><div><h2>Workspaces by spend</h2><p>The ten workspaces that cost the most in this period.</p></div></div>
              <div className="bd flush">{d.top_tenants.length === 0 ? <Empty icon="users" title="No usage yet" /> : (
                <div className="tbl-wrap"><table className="tbl sticky">
                  <thead><tr><th>Workspace</th><th>Plan</th><th className="r">Questions</th><th className="r">Answered</th><th className="r">Cache</th><th className="r">Spend</th><th className="r">Per question</th></tr></thead>
                  <tbody>{d.top_tenants.map((x: any) => (
                    <tr key={x.id} className="click" onClick={() => go(`admin/workspaces?open=${x.id}`)}>
                      <td><b>{x.name}</b> <Status value={x.status} /></td><td style={{ textTransform: "capitalize" }}>{x.plan_code}</td><td className="r num">{fmtInt(x.answers)}</td>
                      <td className="r num">{fmtPct(x.answers ? x.answered / x.answers : null)}</td><td className="r num">{fmtPct(x.answers ? x.cache_hits / x.answers : null)}</td>
                      <td className="r num">{usd(x.cost_micros)}</td><td className="r num">{x.answers ? fmtUsd(x.cost_micros / 1e6 / x.answers) : "—"}</td></tr>
                  ))}</tbody>
                </table></div>
              )}</div></div>
          </>
        )}
      </div>
    </>
  );
}

// =========================================================================================== workspaces
const STATUSES: [string, string][] = [["", "All"], ["pending", "Pending"], ["active", "Active"], ["suspended", "Suspended"], ["rejected", "Rejected"]];

export function Workspaces({ query }: { query: URLSearchParams }) {
  const toast = useToast();
  const [status, setStatus] = useState(query.get("status") || "");
  const [plan, setPlan] = useState("");
  const [q, setQ] = useState("");
  const dq = useDebounced(q);
  const plans = useLoad<any[]>(() => api(`${P}/plans`), []);
  const list = useLoad<any>(() => api(`${P}/tenants?${new URLSearchParams({ ...(status && { status }), ...(plan && { plan }), ...(dq && { q: dq }), limit: "200" })}`), [status, plan, dq]);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<string | null>(query.get("open"));
  const [ask, setAsk] = useState<{ action: string; ids: string[] } | null>(null);
  const views = useSavedViews("workspaces");
  const filters = { status, plan, q };
  useEffect(() => setPicked(new Set()), [status, plan, dq]);
  const items: any[] = list.data?.items || [];
  const counts = list.data?.counts || {};
  const run = async (action: string, ids: string[], reason = "") => {
    try {
      const r = await api(`${P}/tenants/bulk`, { body: { action, ids, reason } });
      const n = r.succeeded.length;
      const verb = ({ approve: "approved", reject: "rejected", suspend: "suspended", reactivate: "reactivated" } as any)[action];
      if (r.failed.length) toast(`${n} ${verb}; ${r.failed.length} could not be: ${r.failed[0].message}`, true);
      else toast(`${n} workspace${n === 1 ? "" : "s"} ${verb}.`);
      setPicked(new Set()); list.reload();
    } catch (e: any) { toast(e.message, true); }
  };
  const act = (action: string, ids: string[]) => (action === "reject" || action === "suspend" ? setAsk({ action, ids }) : run(action, ids));
  const all = items.length > 0 && items.every((t) => picked.has(t.id));
  const toggle = (id: string) => setPicked((p) => { const n = new Set(p); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const pendingItems = items.filter((t) => t.status === "pending");
  return (
    <>
      <PageHead title="Workspaces" sub="Approve new sign-ups, find a workspace by name or owner email, and act on several at once." />
      <div className="stack">
        {status === "" && !dq && pendingItems.length > 0 && (
          <div className="card"><div className="hd"><div><h2>Waiting for approval ({counts.pending || pendingItems.length})</h2><p>Approving creates the workspace's search index, storage and website key. The owner can start as soon as they sign in.</p></div>
            {pendingItems.length > 1 && <Button size="sm" onClick={() => act("approve", pendingItems.map((t) => t.id))}>Approve all {pendingItems.length}</Button>}</div>
            <div className="bd queue">{pendingItems.slice(0, 8).map((t) => (
              <div key={t.id} className="qitem">
                <div><b>{t.name}</b> <span className="faint small">/{t.slug}</span><div className="who">{t.owner_email || "no owner"} · {t.plan_name} · signed up {fmtAgo(t.created_at)}</div></div>
                <div className="row"><Button size="sm" kind="ghost" onClick={() => setOpen(t.id)}>Details</Button>
                  <Button size="sm" onClick={() => act("reject", [t.id])}>Reject</Button>
                  <Button size="sm" kind="primary" onClick={() => act("approve", [t.id])}>Approve</Button></div>
              </div>
            ))}</div></div>
        )}
        <div className="card">
          <div className="toolbar">
            <SearchBox label="Search name, slug or email" value={q} onChange={setQ} />
            <Seg label="Status" value={status} onChange={setStatus} options={STATUSES.map(([v, l]) => [v, v && counts[v] != null ? `${l} ${counts[v]}` : l])} />
            <select className="input" aria-label="Plan" value={plan} onChange={(e) => setPlan(e.target.value)}>
              <option value="">All plans</option>{(plans.data || []).map((p) => <option key={p.code} value={p.code}>{p.name}</option>)}
            </select>
            <SavedViews store={views} current={filters} apply={(f) => { setStatus(f.status || ""); setPlan(f.plan || ""); setQ(f.q || ""); }} />
          </div>
          {picked.size > 0 && (
            <div className="bulkbar" role="region" aria-label="Bulk actions">
              <b>{picked.size} selected</b>
              <Button size="sm" onClick={() => act("approve", [...picked])}>Approve</Button>
              <Button size="sm" onClick={() => act("reactivate", [...picked])}>Reactivate</Button>
              <Button size="sm" onClick={() => act("suspend", [...picked])}>Suspend</Button>
              <Button size="sm" onClick={() => act("reject", [...picked])}>Reject</Button>
              <Button size="sm" kind="ghost" onClick={() => setPicked(new Set())}>Clear</Button>
            </div>
          )}
          {list.error && <div className="bd"><ErrorNote text={list.error} retry={list.reload} /></div>}
          {!list.data && list.loading ? <Skeleton lines={6} /> : items.length === 0 ? (
            <Empty icon="search" title="No workspaces match">Clear the search or choose another status.</Empty>
          ) : (
            <div className="tbl-wrap cardify"><table className="tbl sticky">
              <thead><tr><th className="cb"><input type="checkbox" aria-label="Select all" checked={all} onChange={() => setPicked(all ? new Set() : new Set(items.map((t) => t.id)))} /></th>
                <th>Workspace</th><th>Status</th><th>Plan</th><th>Owner</th><th className="r">Answers, 30 d</th><th>Last active</th><th>Created</th></tr></thead>
              <tbody>{items.map((t) => (
                <tr key={t.id} className={`click${picked.has(t.id) ? " picked" : ""}`} onClick={() => setOpen(t.id)}>
                  <td className="cb" onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label={`Select ${t.name}`} checked={picked.has(t.id)} onChange={() => toggle(t.id)} /></td>
                  <td><b>{t.name}</b><div className="small faint">/{t.slug}</div></td><td><Status value={t.status} /></td>
                  <td>{t.plan_name}{t.subscription_status && t.subscription_status !== "active" ? <div className="small muted">{t.subscription_status.replace("_", " ")}</div> : null}</td>
                  <td className="clip">{t.owner_email || "—"}</td><td className="r num">{fmtInt(t.messages_30d)}</td>
                  <td className="muted">{fmtAgo(t.last_message_at)}</td><td className="muted">{fmtAgo(t.created_at)}</td>
                </tr>
              ))}</tbody>
            </table>
              <div className="cards-m">{items.map((t) => (
                <button key={t.id} type="button" className="mcard" style={{ all: "unset", cursor: "pointer" }} onClick={() => setOpen(t.id)}>
                  <div className="mcard"><div className="row" style={{ justifyContent: "space-between" }}><b>{t.name}</b><Status value={t.status} /></div>
                    <span className="small muted">{t.owner_email || "no owner"} · {t.plan_name}</span><span className="small faint">{fmtInt(t.messages_30d)} answers in 30 days · created {fmtAgo(t.created_at)}</span></div>
                </button>
              ))}</div>
            </div>
          )}
        </div>
      </div>
      {open && <WorkspaceDrawer id={open} plans={plans.data || []} onClose={() => setOpen(null)} onChanged={list.reload} act={act} />}
      {ask && <ReasonDialog action={ask.action} count={ask.ids.length} onClose={() => setAsk(null)} onSubmit={async (reason) => { await run(ask.action, ask.ids, reason); setAsk(null); }} />}
    </>
  );
}

function ReasonDialog({ action, count, onClose, onSubmit }: { action: string; count: number; onClose: () => void; onSubmit: (r: string) => Promise<void> }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const verb = action === "reject" ? "Reject" : "Suspend";
  return (
    <Dialog title={`${verb} ${count} workspace${count === 1 ? "" : "s"}`} onClose={onClose}
      footer={<><Button kind="ghost" onClick={onClose}>Cancel</Button>
        <Button kind="danger" loading={busy} disabled={!reason.trim()} onClick={async () => { setBusy(true); await onSubmit(reason); setBusy(false); }}>{verb}</Button></>}>
      <p className="muted">{action === "reject" ? "The owner sees this reason when they sign in and cannot use the workspace." : "The chat stops answering on their website and the console becomes read-only until you reactivate it. The owner sees this reason when they sign in."}</p>
      <Field label="Reason" htmlFor="rs"><textarea id="rs" className="ta" rows={3} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
    </Dialog>
  );
}

function WorkspaceDrawer({ id, plans, onClose, onChanged, act }: any) {
  const toast = useToast();
  const { data, error, reload } = useLoad<any>(() => api(`${P}/tenants/${id}`), [id]);
  const [paid, setPaid] = useState(false);
  const t = data?.tenant;
  const u = data?.usage || {};
  const sub = data?.subscription;
  const changePlan = async (code: string) => {
    try { await api(`${P}/tenants/${id}/subscription`, { method: "PATCH", body: { plan_code: code } }); toast("Plan changed."); reload(); onChanged(); }
    catch (e: any) { toast(e.message, true); }
  };
  const go = async (action: string) => { await act(action, [id]); setTimeout(reload, 300); };
  return (
    <Drawer title={t?.name || "Workspace"} onClose={onClose}
      footer={t && <>
        {t.status === "pending" && <><Button onClick={() => go("reject")}>Reject</Button><Button kind="primary" onClick={() => go("approve")}>Approve</Button></>}
        {t.status === "active" && <Button kind="danger" onClick={() => go("suspend")}>Suspend</Button>}
        {t.status === "suspended" && <Button kind="primary" onClick={() => go("reactivate")}>Reactivate</Button>}
        {t.status === "active" && <Button onClick={() => setPaid(true)}>Record payment</Button>}
        <Button kind="ghost" onClick={async () => {
          try { await download(`${P}/tenants/${id}/export`, "onechat-export.zip"); toast("Export downloaded."); } catch (e: any) { toast(e.message, true); }
        }}>Export data</Button>
      </>}>
      {error ? <ErrorNote text={error} retry={reload} /> : !t ? <Skeleton lines={8} /> : (
        <>
          <div className="row"><Status value={t.status} /><span className="faint small">/{t.slug}</span>{t.processing_mode === "private" && <span className="badge b-brand plain">Private processing</span>}</div>
          {t.status_reason && <div className="note"><Icon name="alert" />{t.status_reason}</div>}
          <dl className="kv">
            <dt>Owner</dt><dd>{(data.owners || []).map((o: any) => o.email).join(", ") || "—"}</dd>
            <dt>Created</dt><dd>{new Date(t.created_at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })}</dd>
            <dt>Approved</dt><dd>{t.approved_at ? fmtAgo(t.approved_at) : "—"}</dd>
            <dt>Index</dt><dd className="mono">generation {t.index_generation} · {t.index_tier}</dd>
          </dl>
          <div><h3 style={{ marginBottom: 8 }}>Usage</h3>
            <dl className="kv">
              <dt>Answers this month</dt><dd className="num">{fmtInt(u.messages_this_month)}{sub?.monthly_messages ? ` of ${fmtInt(sub.monthly_messages)}` : ""}</dd>
              <dt>Spend this month</dt><dd className="num">{usd(u.cost_micros_this_month)} <span className="faint small">estimated</span></dd>
              <dt>Documents</dt><dd className="num">{fmtInt(u.documents)} · {fmtBytes(u.storage_bytes)}</dd>
              <dt>Websites · FAQs</dt><dd className="num">{fmtInt(u.web_sources)} · {fmtInt(u.faqs)}</dd>
              <dt>Members</dt><dd className="num">{fmtInt(u.members)}</dd>
              <dt>Last question</dt><dd>{fmtAgo(u.last_message_at)}</dd>
            </dl></div>
          <div><h3 style={{ marginBottom: 8 }}>Plan and payment</h3>
            <div className="row">
              <select className="input" style={{ width: "auto" }} aria-label="Plan" value={t.plan_code} onChange={(e) => changePlan(e.target.value)}>
                {plans.map((p: any) => <option key={p.code} value={p.code}>{p.name}</option>)}
              </select>
              {sub && <><Status value={sub.status === "active" ? "active" : sub.status} /><span className="small muted">paid until {new Date(sub.current_period_end).toLocaleDateString("en-GB", { dateStyle: "medium" })}</span></>}
            </div></div>
          {(data.jobs || []).length > 0 && <div><h3 style={{ marginBottom: 8 }}>Recent jobs</h3>
            <div className="tbl-wrap"><table className="tbl"><tbody>{data.jobs.map((j: any) => (
              <tr key={j.id}><td>{j.kind}</td><td><Status value={j.status} /></td><td className="small muted">{j.error_code || j.stage || ""}</td><td className="muted">{fmtAgo(j.created_at)}</td></tr>
            ))}</tbody></table></div></div>}
        </>
      )}
      {paid && <MarkPaid id={id} onClose={() => setPaid(false)} onDone={() => { setPaid(false); reload(); }} />}
    </Drawer>
  );
}

function MarkPaid({ id, onClose, onDone }: any) {
  const toast = useToast();
  const today = new Date().toISOString().slice(0, 10);
  const month = new Date(Date.now() + 30 * 864e5).toISOString().slice(0, 10);
  const [f, setF] = useState({ amount: "", method: "mobile_wallet", reference: "", start: today, end: month });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true); setErr("");
    try {
      await api(`${P}/tenants/${id}/subscription/mark-paid`, { body: { amount_minor: Math.round(Number(f.amount) * 100), currency: "BDT", method: f.method,
        reference: f.reference || null, period_start: `${f.start}T00:00:00Z`, period_end: `${f.end}T00:00:00Z` } });
      toast("Payment recorded."); onDone();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <Dialog title="Record a payment" onClose={onClose} footer={<><Button kind="ghost" onClick={onClose}>Cancel</Button><Button kind="primary" loading={busy} disabled={!(Number(f.amount) >= 0) || !f.amount} onClick={save}>Record payment</Button></>}>
      {err && <div className="note bad"><Icon name="alert" />{err}</div>}
      <div className="grid g2">
        <Field label="Amount (BDT)" htmlFor="mp-a"><input id="mp-a" className="input num" inputMode="decimal" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></Field>
        <Field label="Method" htmlFor="mp-m"><select id="mp-m" className="input" value={f.method} onChange={(e) => setF({ ...f, method: e.target.value })}>
          {[["mobile_wallet", "bKash / Nagad"], ["bank_transfer", "Bank transfer"], ["card", "Card"], ["cash", "Cash"], ["other", "Other"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
      </div>
      <Field label="Reference (optional)" htmlFor="mp-r" hint="Transaction ID or invoice number"><input id="mp-r" className="input" value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} /></Field>
      <div className="grid g2">
        <Field label="Covers from" htmlFor="mp-s"><input id="mp-s" className="input" type="date" value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} /></Field>
        <Field label="Until" htmlFor="mp-e"><input id="mp-e" className="input" type="date" value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} /></Field>
      </div>
    </Dialog>
  );
}

// =========================================================================================== users
export function Users({ me }: { me: any }) {
  const toast = useToast();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [role, setRole] = useState("");
  const dq = useDebounced(q);
  const list = useLoad<any>(() => api(`${P}/users?${new URLSearchParams({ ...(dq && { q: dq }), ...(status && { status }), ...(role && { admins: role === "admin" ? "true" : "false" }), limit: "200" })}`), [dq, status, role]);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const views = useSavedViews("users");
  useEffect(() => setPicked(new Set()), [dq, status, role]);
  const items: any[] = list.data?.items || [];
  const patch = async (ids: string[], body: any, done: string) => {
    const results = await Promise.allSettled(ids.map((id) => api(`${P}/users/${id}`, { method: "PATCH", body })));
    const bad = results.filter((r) => r.status === "rejected") as PromiseRejectedResult[];
    if (bad.length) toast(`${ids.length - bad.length} ${done}; ${bad.length} not changed: ${bad[0].reason?.message}`, true);
    else toast(`${ids.length} ${ids.length === 1 ? "user" : "users"} ${done}.`);
    setPicked(new Set()); list.reload();
  };
  const all = items.length > 0 && items.every((u) => picked.has(u.id));
  const [resetFor, setResetFor] = useState<any>(null);
  return (
    <>
      <PageHead title="Users" sub="Everyone with an account. Disabling someone or resetting their password signs them out everywhere at once." />
      <div className="card">
        <div className="toolbar">
          <SearchBox label="Search email or name" value={q} onChange={setQ} />
          <Seg label="Status" value={status} onChange={setStatus} options={[["", "All"], ["active", "Active"], ["disabled", "Disabled"]]} />
          <Seg label="Role" value={role} onChange={setRole} options={[["", "Everyone"], ["admin", "Platform admins"], ["member", "Workspace users"]]} />
          <SavedViews store={views} current={{ q, status, role }} apply={(f) => { setQ(f.q || ""); setStatus(f.status || ""); setRole(f.role || ""); }} />
        </div>
        {picked.size > 0 && (
          <div className="bulkbar" role="region" aria-label="Bulk actions"><b>{picked.size} selected</b>
            <Button size="sm" onClick={() => patch([...picked], { status: "active" }, "enabled")}>Enable</Button>
            <Button size="sm" onClick={() => confirm(`Disable ${picked.size} accounts? They are signed out immediately.`) && patch([...picked], { status: "disabled" }, "disabled")}>Disable</Button>
            <Button size="sm" kind="ghost" onClick={() => setPicked(new Set())}>Clear</Button></div>
        )}
        {list.error && <div className="bd"><ErrorNote text={list.error} retry={list.reload} /></div>}
        {!list.data && list.loading ? <Skeleton lines={6} /> : items.length === 0 ? <Empty icon="users" title="No users match" /> : (
          <div className="tbl-wrap"><table className="tbl sticky">
            <thead><tr><th className="cb"><input type="checkbox" aria-label="Select all" checked={all} onChange={() => setPicked(all ? new Set() : new Set(items.map((u) => u.id)))} /></th>
              <th>User</th><th>Workspaces</th><th>Status</th><th>Last sign-in</th><th /></tr></thead>
            <tbody>{items.map((u) => {
              const self = u.id === me.user.id;
              return (
                <tr key={u.id} className={picked.has(u.id) ? "picked" : ""}>
                  <td className="cb"><input type="checkbox" aria-label={`Select ${u.email}`} disabled={self} checked={picked.has(u.id)} onChange={() => setPicked((p) => { const n = new Set(p); n.has(u.id) ? n.delete(u.id) : n.add(u.id); return n; })} /></td>
                  <td><b>{u.full_name || u.email}</b>{u.is_platform_admin && <span className="badge b-brand plain" style={{ marginLeft: 6 }}>Platform admin</span>}<div className="small muted">{u.email}</div></td>
                  <td className="wrap small">{u.workspaces.map((w: any) => `${w.name}${w.role === "tenant_admin" ? "" : " (viewer)"}`).join(", ") || <span className="faint">—</span>}</td>
                  <td><Status value={u.status === "active" ? "active" : "disabled"} />{u.must_change_password && <div className="small muted" style={{ marginTop: 4 }}>Temporary password</div>}</td>
                  <td className="muted">{fmtAgo(u.last_login_at)}</td>
                  <td className="r" style={{ whiteSpace: "nowrap" }}>
                    {!self && <Button size="sm" kind="ghost" onClick={() => patch([u.id], { is_platform_admin: !u.is_platform_admin }, u.is_platform_admin ? "removed from admins" : "made platform admin")}>{u.is_platform_admin ? "Remove admin" : "Make admin"}</Button>}
                    {!self && <Button size="sm" kind="ghost" onClick={() => setResetFor(u)}>Reset password</Button>}
                    {!self && <Button size="sm" kind="ghost" onClick={() => patch([u.id], { status: u.status === "active" ? "disabled" : "active" }, u.status === "active" ? "disabled" : "enabled")}>{u.status === "active" ? "Disable" : "Enable"}</Button>}
                    {self && <span className="small faint">you</span>}
                  </td>
                </tr>
              );
            })}</tbody>
          </table></div>
        )}
      </div>
      {resetFor && <ResetPasswordDialog user={resetFor} onClose={() => { setResetFor(null); list.reload(); }} />}
    </>
  );
}

/** Issues a temporary password (there is no email). Shown once; the admin passes it on by phone or chat. */
function ResetPasswordDialog({ user, onClose }: { user: any; onClose: () => void }) {
  const [temp, setTemp] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  return (
    <Dialog title={temp ? "Temporary password" : `Reset password for ${user.full_name || user.email}?`} onClose={onClose}
      footer={temp ? <Button kind="primary" onClick={onClose}>Done</Button> : <><Button kind="ghost" onClick={onClose}>Cancel</Button>
        <Button kind="primary" loading={busy} onClick={async () => {
          setBusy(true); setErr("");
          try { setTemp((await api(`${P}/users/${user.id}/reset-password`, { body: {} })).temporary_password); }
          catch (e: any) { setErr(e.message); } finally { setBusy(false); }
        }}>Reset password</Button></>}>
      {err && <div className="note bad" role="alert"><Icon name="alert" />{err}</div>}
      {!temp ? (
        <p>{user.email} is signed out everywhere and gets a one-time temporary password. At their next sign-in they must choose a new password.</p>
      ) : (
        <div className="stack" style={{ gap: 12 }}>
          <p>Give this password to {user.email} by phone or chat. It is shown only once.</p>
          <div className="row temp-pw">
            <code className="mono" aria-label="Temporary password">{temp}</code>
            <Button size="sm" icon="copy" onClick={async () => { try { await navigator.clipboard.writeText(temp); setCopied(true); } catch { /* select it by hand */ } }}>{copied ? "Copied" : "Copy"}</Button>
          </div>
        </div>
      )}
    </Dialog>
  );
}

// =========================================================================================== providers & keys
const KINDS = [["openai", "OpenAI"], ["anthropic", "Anthropic"], ["gemini", "Google Gemini"], ["groq", "Groq"], ["openrouter", "OpenRouter"], ["openai_compatible", "OpenAI-compatible"]];

export function Providers() {
  const toast = useToast();
  const list = useLoad<any[]>(() => api(`${P}/providers`), []);
  const models = useLoad<any[]>(() => api(`${P}/models`), []);
  const [adding, setAdding] = useState(false);
  const [keyFor, setKeyFor] = useState<any>(null);
  const [rotating, setRotating] = useState(false);
  return (
    <>
      <PageHead title="Providers and keys" sub="The AI services OneChat calls, their API keys and what each has cost. Keys are encrypted and can never be shown again.">
        <Button loading={rotating} onClick={async () => {
          if (!confirm("Re-encrypt every stored key with the newest key-encryption key?")) return;
          setRotating(true);
          try { const r = await api(`${P}/keys/rotate-kek`, { method: "POST" }); toast(`Re-encrypted ${r.rewrapped ?? "all"} keys.`); } catch (e: any) { toast(e.message, true); } finally { setRotating(false); }
        }}>Rotate encryption</Button>
        <Button kind="primary" icon="plus" onClick={() => setAdding(true)}>Add provider</Button>
      </PageHead>
      {list.error && <ErrorNote text={list.error} retry={list.reload} />}
      {!list.data ? <div className="card"><Skeleton lines={6} /></div> : list.data.length === 0 ? (
        <div className="card"><Empty icon="cpu" title="No providers yet" action={<Button kind="primary" onClick={() => setAdding(true)}>Add provider</Button>}>Add at least one AI provider and key before approving workspaces.</Empty></div>
      ) : (
        <div className="grid g2" style={{ alignItems: "start" }}>{list.data.map((p) => (
          <ProviderCard key={p.id} p={p} models={(models.data || []).filter((m) => m.provider_id === p.id)} onAddKey={() => setKeyFor(p)} onChanged={list.reload} />
        ))}</div>
      )}
      {adding && <ProviderDialog onClose={() => setAdding(false)} onDone={() => { setAdding(false); list.reload(); }} />}
      {keyFor && <KeyDialog p={keyFor} onClose={() => setKeyFor(null)} onDone={() => { setKeyFor(null); list.reload(); }} />}
    </>
  );
}

function ProviderCard({ p, models, onAddKey, onChanged }: any) {
  const toast = useToast();
  const bal = useLoad<any>(() => api(`${P}/providers/${p.id}/balance?days=30`), [p.id]);
  const [testing, setTesting] = useState<Record<string, any>>({});
  const [model, setModel] = useState<string>(models[0]?.model_name || "");
  useEffect(() => { if (!model && models[0]) setModel(models[0].model_name); }, [models]);
  const test = async (k: any) => {
    if (!model) { toast("Add a model for this provider first; the test sends one tiny request to it.", true); return; }
    setTesting((t) => ({ ...t, [k.id]: { running: true } }));
    try {
      const r = await api(`${P}/providers/${p.id}/keys/${k.id}/test`, { body: { model_name: model } });
      setTesting((t) => ({ ...t, [k.id]: r }));
    } catch (e: any) { setTesting((t) => ({ ...t, [k.id]: { ok: false, detail: e.message } })); }
  };
  const setStatus = async (k: any, status: string) => {
    try { await api(`${P}/providers/${p.id}/keys/${k.id}/status`, { body: { status } }); toast(status === "active" ? "Key enabled." : status === "disabled" ? "Key disabled." : "Key retired."); onChanged(); }
    catch (e: any) { toast(e.message, true); }
  };
  // Deleting asks for a second click on the same button within 5 seconds.
  const [confirm, setConfirm] = useState<string>("");
  useEffect(() => { if (!confirm) return; const t = setTimeout(() => setConfirm(""), 5000); return () => clearTimeout(t); }, [confirm]);
  const deleteKey = async (k: any) => {
    if (confirm !== k.id) { setConfirm(k.id); return; }
    setConfirm("");
    try { await api(`${P}/providers/${p.id}/keys/${k.id}`, { method: "DELETE" }); toast("Key deleted. It can now be added to another provider."); onChanged(); }
    catch (e: any) { toast(e.message, true); }
  };
  const deleteProvider = async () => {
    if (confirm !== p.id) { setConfirm(p.id); return; }
    setConfirm("");
    try { await api(`${P}/providers/${p.id}`, { method: "DELETE" }); toast(`${p.name} deleted.`); onChanged(); }
    catch (e: any) { toast(e.message, true); }
  };
  const balFor = (id: string) => bal.data?.keys?.find((x: any) => x.key_id === id);
  return (
    <div className="card">
      <div className="hd"><div><h2>{p.name}</h2><p>{[KINDS.find((k) => k[0] === p.kind)?.[1] || p.kind].filter((k) => k !== p.name).concat(p.base_url ? [p.base_url] : []).join(" · ") || "\u00a0"}</p></div>
        <Switch checked={p.is_enabled} label={p.is_enabled ? "On" : "Off"} onChange={async (v) => {
          try { await api(`${P}/providers/${p.id}`, { method: "PATCH", body: { is_enabled: v } }); onChanged(); } catch (e: any) { toast(e.message, true); }
        }} /></div>
      <div className="bd pcard">
        <div className="row small">
          <span className={`badge ${p.trains_on_api_data === "no" ? "b-ok" : p.trains_on_api_data === "yes" ? "b-bad" : "b-warn"}`}>Trains on data: {p.trains_on_api_data || "unknown"}</span>
          {p.zdr_mode !== "none" && <span className="badge b-ok">Zero retention ({p.zdr_mode})</span>}
          {p.paid_tier_confirmed && <span className="badge b-neutral plain">Paid tier</span>}
        </div>
        {models.length > 0 && (
          <div className="row small"><label htmlFor={`tm-${p.id}`} className="muted">Test with</label>
            <select id={`tm-${p.id}`} className="input" style={{ width: "auto", minHeight: 30 }} value={model} onChange={(e) => setModel(e.target.value)}>
              {models.map((m: any) => <option key={m.id} value={m.model_name}>{m.display_name || m.model_name}</option>)}</select></div>
        )}
        <div className="keys">{(p.keys || []).length === 0 ? <p className="muted">No keys yet.</p> : p.keys.map((k: any) => {
          const r = testing[k.id];
          const b = balFor(k.id);
          return (
            <div key={k.id} className="krow">
              <div>
                <div className="row"><b>{k.label}</b><span className="mono">{k.masked}</span><Status value={k.status === "active" ? "active" : "disabled"} /></div>
                <div className="spark">
                  {b && <><Sparkline values={b.sparkline} label={`Daily spend, ${k.label}`} />
                    <span className="small">{b.balance_micros != null ? <>{usd(b.balance_micros)} left</> : <>{usd(b.spend_micros)} in 30 days</>}
                      {" "}<span className={`badge plain ${b.estimated ? "b-neutral" : "b-ok"}`} title={b.estimated ? "From OneChat's usage ledger, not the provider" : "Reported by the provider"}>{b.estimated ? "Estimated" : "From provider"}</span></span></>}
                </div>
                <div className="res" aria-live="polite">
                  {r?.running ? <span className="muted">Testing…</span>
                    : r ? <span style={{ color: r.ok ? "var(--success)" : "var(--danger)" }}>{r.ok ? `Works · ${r.latency_ms} ms` : `Failed: ${r.detail}`}</span>
                    : k.last_test_at ? <span className="faint">Last test {fmtAgo(k.last_test_at)}: {k.last_test_ok ? "worked" : "failed"}</span> : <span className="faint">Never tested</span>}
                </div>
              </div>
              <div className="row" style={{ flexWrap: "nowrap" }}>
                <Button size="sm" loading={r?.running} onClick={() => test(k)}>Test</Button>
                {k.status === "active" ? <Button size="sm" kind="ghost" onClick={() => setStatus(k, "disabled")}>Disable</Button> : <>
                  <Button size="sm" kind="ghost" onClick={() => setStatus(k, "active")}>Enable</Button>
                  <Button size="sm" kind={confirm === k.id ? "danger" : "ghost"} aria-label={confirm === k.id ? `Click again to delete ${k.label}` : `Delete ${k.label}`} onClick={() => deleteKey(k)}>{confirm === k.id ? "Click again to delete" : "Delete"}</Button></>}
              </div>
            </div>
          );
        })}</div>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <Button size="sm" icon="plus" onClick={onAddKey}>Add key</Button>
          <Button size="sm" kind={confirm === p.id ? "danger" : "ghost"} onClick={deleteProvider}
            aria-label={confirm === p.id ? `Click again to delete ${p.name}` : `Delete provider ${p.name}`}>{confirm === p.id ? "Click again to delete" : "Delete provider"}</Button>
        </div>
        {confirm === p.id && <p className="small muted" role="status">Only a provider that was never used and is in no plan can be deleted; otherwise turn it off.</p>}
      </div>
    </div>
  );
}

function ProviderDialog({ onClose, onDone }: any) {
  const [f, setF] = useState<any>({ kind: "openai", name: "", base_url: "", trains_on_api_data: "no", zdr_mode: "none", paid_tier_confirmed: false, first_token_timeout_ms: 4000, total_timeout_ms: 30000 });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <Dialog title="Add provider" onClose={onClose} footer={<><Button kind="ghost" onClick={onClose}>Cancel</Button>
      <Button kind="primary" loading={busy} onClick={async () => {
        setBusy(true); setErr("");
        try { await api(`${P}/providers`, { body: { ...f, base_url: f.base_url || null } }); onDone(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
      }}>Add provider</Button></>}>
      {err && <div className="note bad"><Icon name="alert" />{err}</div>}
      <div className="grid g2">
        <Field label="Kind" htmlFor="pv-k"><select id="pv-k" className="input" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>{KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
        <Field label="Name" htmlFor="pv-n"><input id="pv-n" className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
      </div>
      {(f.kind === "openai_compatible" || f.kind === "openrouter") && <Field label="Base URL" htmlFor="pv-u" hint="https://… for remote services. A model server on this machine or your network may use http, for example http://host.docker.internal:11434/v1 (Ollama on the same computer)."><input id="pv-u" className="input" type="url" placeholder="https://api.example.com/v1" value={f.base_url} onChange={(e) => setF({ ...f, base_url: e.target.value })} /></Field>}
      <div className="grid g2">
        <Field label="Wait for the first words (seconds)" htmlFor="pv-ft" hint="If nothing arrives in time, the next model in the plan is tried. Local models usually need 20–60."><input id="pv-ft" className="input num" type="number" min={1} max={60} value={f.first_token_timeout_ms / 1000} onChange={(e) => setF({ ...f, first_token_timeout_ms: Math.round(Number(e.target.value || 4) * 1000) })} /></Field>
        <Field label="Total time limit (seconds)" htmlFor="pv-tt" hint="The longest one answer may take."><input id="pv-tt" className="input num" type="number" min={5} max={300} value={f.total_timeout_ms / 1000} onChange={(e) => setF({ ...f, total_timeout_ms: Math.round(Number(e.target.value || 30) * 1000) })} /></Field>
      </div>
      <div className="grid g2">
        <Field label="Trains on API data?"><Seg label="Trains on API data" value={f.trains_on_api_data} onChange={(v) => setF({ ...f, trains_on_api_data: v })} options={[["no", "No"], ["yes", "Yes"], ["unknown", "Unknown"]]} /></Field>
        <Field label="Zero data retention"><Seg label="Zero data retention" value={f.zdr_mode} onChange={(v) => setF({ ...f, zdr_mode: v })} options={[["none", "None"], ["account", "Account"], ["request", "Per request"]]} /></Field>
      </div>
      <Switch checked={f.paid_tier_confirmed} onChange={(v) => setF({ ...f, paid_tier_confirmed: v })} label="We are on a paid tier with this provider" />
    </Dialog>
  );
}

function KeyDialog({ p, onClose, onDone }: any) {
  const [label, setLabel] = useState("Production");
  const [secret, setSecret] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <Dialog title={`Add a key to ${p.name}`} onClose={onClose} footer={<><Button kind="ghost" onClick={onClose}>Cancel</Button>
      <Button kind="primary" loading={busy} disabled={secret.length < 8} onClick={async () => {
        setBusy(true); setErr("");
        try { await api(`${P}/providers/${p.id}/keys`, { body: { label, secret } }); setSecret(""); onDone(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
      }}>Save key</Button></>}>
      {err && <div className="note bad"><Icon name="alert" />{err}</div>}
      <Field label="Label" htmlFor="ky-l"><input id="ky-l" className="input" value={label} onChange={(e) => setLabel(e.target.value)} /></Field>
      <Field label="API key" htmlFor="ky-s" hint="Encrypted as soon as it is saved. You will only ever see the last four characters."><input id="ky-s" className="input mono" type="password" autoComplete="off" spellCheck={false} value={secret} onChange={(e) => setSecret(e.target.value.trim())} /></Field>
    </Dialog>
  );
}

// =========================================================================================== models
const perM = (micros: number | null | undefined) => (micros == null ? "—" : `$${(micros / 1e6).toFixed(micros < 1e6 ? 3 : 2)}`);

export function Models() {
  const toast = useToast();
  const list = useLoad<any[]>(() => api(`${P}/models`), []);
  const providers = useLoad<any[]>(() => api(`${P}/providers`), []);
  const profiles = useLoad<any[]>(() => api(`${P}/embedding-profiles`), []);
  const [adding, setAdding] = useState(false);
  const [price, setPrice] = useState<any>(null);
  const [addingProfile, setAddingProfile] = useState(false);
  return (
    <>
      <PageHead title="Models" sub="Models workspaces can be assigned, with the prices used to estimate cost. Price changes apply from their start date; past costs are not recalculated.">
        <Button kind="primary" icon="plus" disabled={!providers.data?.length} onClick={() => setAdding(true)}>Add model</Button>
      </PageHead>
      {list.error && <ErrorNote text={list.error} retry={list.reload} />}
      <div className="stack">
        <div className="card">{!list.data ? <Skeleton lines={5} /> : list.data.length === 0 ? <Empty icon="cpu" title="No models yet">Add a provider first, then its models.</Empty> : (
          <div className="tbl-wrap"><table className="tbl sticky">
            <thead><tr><th>Model</th><th>Provider</th><th className="r">Context</th><th className="r">Input / 1M</th><th className="r">Cached / 1M</th><th className="r">Output / 1M</th><th>Prompt cache</th><th /></tr></thead>
            <tbody>{list.data.map((m) => {
              const pr = m.current_price || {};
              return (
                <tr key={m.id}><td><b>{m.display_name || m.model_name}</b><div className="mono faint">{m.model_name}</div></td><td>{m.provider_name}</td>
                  <td className="r num">{fmtInt(m.context_window)}</td><td className="r num">{perM(pr.input_micros_per_mtok)}</td><td className="r num">{perM(pr.cached_input_micros_per_mtok)}</td>
                  <td className="r num">{perM(pr.output_micros_per_mtok)}</td><td>{m.supports_prompt_cache ? "Yes" : "No"}</td>
                  <td className="r"><Button size="sm" kind="ghost" onClick={() => setPrice(m)}>New price</Button></td></tr>
              );
            })}</tbody>
          </table></div>
        )}</div>
        <div className="card"><div className="hd"><div><h2>Embedding profiles</h2><p>The model that turns text into vectors for search. Workspaces can't be approved until one profile is the default. Changing a workspace's profile rebuilds its index.</p></div>
          <Button size="sm" icon="plus" disabled={!providers.data} onClick={() => setAddingProfile(true)}>Add profile</Button></div>
          <div className="bd flush">{!profiles.data ? <Skeleton lines={3} /> : profiles.data.length === 0 ? <Empty icon="cpu" title="No embedding profiles yet">Add one and make it the default before approving workspaces.</Empty> : (
            <div className="tbl-wrap"><table className="tbl">
              <thead><tr><th>Profile</th><th>Backend</th><th className="r">Dimensions</th><th>Default</th><th /></tr></thead>
              <tbody>{profiles.data.map((p) => (
                <tr key={p.id}><td><b>{p.name}</b>{p.is_private && <span className="badge b-brand plain" style={{ marginLeft: 6 }}>Private</span>}<div className="mono faint">{p.model_name}</div></td><td>{p.backend}</td><td className="r num">{p.dimension}</td>
                  <td>{p.is_default ? <span className="badge b-brand plain">Default</span> : ""}</td>
                  <td className="r">{!p.is_default && <Button size="sm" kind="ghost" onClick={async () => {
                    if (!confirm(`Make ${p.name} the default for new workspaces? Existing workspaces keep theirs.`)) return;
                    try { await api(`${P}/embedding-profiles/${p.id}/default`, { method: "POST" }); toast("Default changed."); profiles.reload(); } catch (e: any) { toast(e.message, true); }
                  }}>Make default</Button>}</td></tr>
              ))}</tbody>
            </table></div>
          )}</div></div>
      </div>
      {adding && <ModelDialog providers={providers.data || []} onClose={() => setAdding(false)} onDone={() => { setAdding(false); list.reload(); }} />}
      {price && <PriceDialog m={price} onClose={() => setPrice(null)} onDone={() => { setPrice(null); list.reload(); }} />}
      {addingProfile && <ProfileDialog providers={providers.data || []} first={!profiles.data?.length} onClose={() => setAddingProfile(false)}
        onDone={() => { setAddingProfile(false); profiles.reload(); }} />}
    </>
  );
}

function ProfileDialog({ providers, first, onClose, onDone }: any) {
  const toast = useToast();
  const [f, setF] = useState<any>({ name: "", backend: providers.length ? "hosted" : "local_tei", provider_id: providers[0]?.id || "", base_url: "", model_name: "",
    dimension: 1536, max_input_tokens: 8191, query_prefix: "", passage_prefix: "", normalize: true, make_default: first });
  const [err, setErr] = useState<{ text: string; field?: string }>({ text: "" });
  const [busy, setBusy] = useState(false);
  const hosted = f.backend === "hosted";
  const ready = f.name && f.model_name && (hosted ? f.provider_id : f.base_url);
  return (
    <Dialog title="Add embedding profile" onClose={onClose} footer={<><Button kind="ghost" onClick={onClose}>Cancel</Button>
      <Button kind="primary" loading={busy} disabled={!ready} onClick={async () => {
        setBusy(true); setErr({ text: "" });
        try {
          await api(`${P}/embedding-profiles`, { body: { name: f.name, backend: f.backend, provider_id: hosted ? f.provider_id : null, base_url: hosted ? null : f.base_url,
            model_name: f.model_name, dimension: Number(f.dimension), max_input_tokens: Number(f.max_input_tokens), query_prefix: f.query_prefix,
            passage_prefix: f.passage_prefix, normalize: f.normalize, make_default: f.make_default } });
          toast(f.make_default ? "Profile added and set as the default." : "Profile added."); onDone();
        } catch (e: any) { setErr({ text: e.message, field: e.details?.fields?.[0]?.field || e.details?.field }); } finally { setBusy(false); }
      }}>Add profile</Button></>}>
      {err.text && <div className="note bad"><Icon name="alert" />{err.text}</div>}
      <div className="grid g2">
        <Field label="Name" htmlFor="ep-n" hint="Shown to admins only"><input id="ep-n" className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <Field label="Runs on" htmlFor="ep-b"><select id="ep-b" className="input" value={f.backend} onChange={(e) => setF({ ...f, backend: e.target.value })}>
          <option value="hosted" disabled={!providers.length}>A provider's API</option><option value="local_tei">Self-hosted embedding service</option></select></Field>
      </div>
      {hosted
        ? <Field label="Provider" htmlFor="ep-p" error={err.field === "provider_id" ? err.text : undefined}><select id="ep-p" className="input" value={f.provider_id} onChange={(e) => setF({ ...f, provider_id: e.target.value })}>
            {providers.map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
        : <Field label="Service URL" htmlFor="ep-u" hint="For the bundled service: http://embed" error={err.field === "base_url" ? err.text : undefined}>
            <input id="ep-u" className="input mono" value={f.base_url} onChange={(e) => setF({ ...f, base_url: e.target.value.trim() })} /></Field>}
      <Field label="Model ID" htmlFor="ep-m" hint="Exactly as the provider names it, e.g. text-embedding-3-small"><input id="ep-m" className="input mono" value={f.model_name} onChange={(e) => setF({ ...f, model_name: e.target.value.trim() })} /></Field>
      <div className="grid g2">
        <Field label="Dimensions" htmlFor="ep-d" hint="Vector size the model returns" error={err.field === "dimension" ? err.text : undefined}><input id="ep-d" className="input num" type="number" min={32} max={4096} value={f.dimension} onChange={(e) => setF({ ...f, dimension: e.target.value })} /></Field>
        <Field label="Max input (tokens)" htmlFor="ep-t" error={err.field === "max_input_tokens" ? err.text : undefined}><input id="ep-t" className="input num" type="number" min={16} max={32768} value={f.max_input_tokens} onChange={(e) => setF({ ...f, max_input_tokens: e.target.value })} /></Field>
      </div>
      <div className="grid g2">
        <Field label="Query prefix (optional)" htmlFor="ep-q" hint="Some models need one, e.g. query: "><input id="ep-q" className="input mono" value={f.query_prefix} onChange={(e) => setF({ ...f, query_prefix: e.target.value })} /></Field>
        <Field label="Passage prefix (optional)" htmlFor="ep-pp"><input id="ep-pp" className="input mono" value={f.passage_prefix} onChange={(e) => setF({ ...f, passage_prefix: e.target.value })} /></Field>
      </div>
      <div className="row" style={{ gap: 24 }}>
        <Switch checked={f.normalize} onChange={(v) => setF({ ...f, normalize: v })} label="Normalize vectors" />
        <Switch checked={f.make_default} onChange={(v) => setF({ ...f, make_default: v })} label="Default for new workspaces" />
      </div>
    </Dialog>
  );
}

function usdToMicros(v: string): number { return Math.round(Number(v || 0) * 1e6); }

function ModelDialog({ providers, onClose, onDone }: any) {
  const [f, setF] = useState<any>({ provider_id: providers[0]?.id, model_name: "", display_name: "", context_window: 128000, max_output_tokens: 4096, supports_prompt_cache: false, inp: "", cached: "", out: "" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <Dialog title="Add model" onClose={onClose} footer={<><Button kind="ghost" onClick={onClose}>Cancel</Button>
      <Button kind="primary" loading={busy} disabled={!f.model_name} onClick={async () => {
        setBusy(true); setErr("");
        try {
          await api(`${P}/models`, { body: { provider_id: f.provider_id, model_name: f.model_name, display_name: f.display_name || null, context_window: Number(f.context_window),
            max_output_tokens: Number(f.max_output_tokens), supports_prompt_cache: f.supports_prompt_cache,
            price: f.inp !== "" && f.out !== "" ? { input_micros_per_mtok: usdToMicros(f.inp), output_micros_per_mtok: usdToMicros(f.out), cached_input_micros_per_mtok: f.cached === "" ? null : usdToMicros(f.cached) } : null } });
          onDone();
        } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
      }}>Add model</Button></>}>
      {err && <div className="note bad"><Icon name="alert" />{err}</div>}
      <div className="grid g2">
        <Field label="Provider" htmlFor="md-p"><select id="md-p" className="input" value={f.provider_id} onChange={(e) => setF({ ...f, provider_id: e.target.value })}>{providers.map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
        <Field label="Model ID" htmlFor="md-m" hint="Exactly as the provider names it"><input id="md-m" className="input mono" value={f.model_name} onChange={(e) => setF({ ...f, model_name: e.target.value.trim() })} /></Field>
      </div>
      <Field label="Display name (optional)" htmlFor="md-d"><input id="md-d" className="input" value={f.display_name} onChange={(e) => setF({ ...f, display_name: e.target.value })} /></Field>
      <div className="grid g2">
        <Field label="Context window (tokens)" htmlFor="md-c"><input id="md-c" className="input num" type="number" min={1} value={f.context_window} onChange={(e) => setF({ ...f, context_window: e.target.value })} /></Field>
        <Field label="Max output (tokens)" htmlFor="md-o"><input id="md-o" className="input num" type="number" min={1} value={f.max_output_tokens} onChange={(e) => setF({ ...f, max_output_tokens: e.target.value })} /></Field>
      </div>
      <div className="grid g3">
        <Field label="Input $ / 1M" htmlFor="md-pi"><input id="md-pi" className="input num" inputMode="decimal" value={f.inp} onChange={(e) => setF({ ...f, inp: e.target.value })} /></Field>
        <Field label="Cached input $ / 1M" htmlFor="md-pc"><input id="md-pc" className="input num" inputMode="decimal" value={f.cached} onChange={(e) => setF({ ...f, cached: e.target.value })} /></Field>
        <Field label="Output $ / 1M" htmlFor="md-po"><input id="md-po" className="input num" inputMode="decimal" value={f.out} onChange={(e) => setF({ ...f, out: e.target.value })} /></Field>
      </div>
      <Switch checked={f.supports_prompt_cache} onChange={(v) => setF({ ...f, supports_prompt_cache: v })} label="Supports prompt caching" />
    </Dialog>
  );
}

function PriceDialog({ m, onClose, onDone }: any) {
  const pr = m.current_price || {};
  const toStr = (x: any) => (x == null ? "" : String(x / 1e6));
  const [f, setF] = useState({ inp: toStr(pr.input_micros_per_mtok), cached: toStr(pr.cached_input_micros_per_mtok), out: toStr(pr.output_micros_per_mtok), from: "" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <Dialog title={`New price for ${m.display_name || m.model_name}`} onClose={onClose} footer={<><Button kind="ghost" onClick={onClose}>Cancel</Button>
      <Button kind="primary" loading={busy} onClick={async () => {
        setBusy(true); setErr("");
        try {
          await api(`${P}/models/${m.id}/prices`, { body: { input_micros_per_mtok: usdToMicros(f.inp), output_micros_per_mtok: usdToMicros(f.out),
            cached_input_micros_per_mtok: f.cached === "" ? null : usdToMicros(f.cached), effective_from: f.from ? `${f.from}T00:00:00Z` : null } });
          onDone();
        } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
      }}>Save price</Button></>}>
      {err && <div className="note bad"><Icon name="alert" />{err}</div>}
      <div className="grid g3">
        <Field label="Input $ / 1M" htmlFor="pr-i"><input id="pr-i" className="input num" inputMode="decimal" value={f.inp} onChange={(e) => setF({ ...f, inp: e.target.value })} /></Field>
        <Field label="Cached $ / 1M" htmlFor="pr-c"><input id="pr-c" className="input num" inputMode="decimal" value={f.cached} onChange={(e) => setF({ ...f, cached: e.target.value })} /></Field>
        <Field label="Output $ / 1M" htmlFor="pr-o"><input id="pr-o" className="input num" inputMode="decimal" value={f.out} onChange={(e) => setF({ ...f, out: e.target.value })} /></Field>
      </div>
      <Field label="Applies from" htmlFor="pr-f" hint="Leave empty to apply now."><input id="pr-f" className="input" type="date" value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} /></Field>
    </Dialog>
  );
}

// =========================================================================================== plans
const PLAN_FIELDS: [string, string, string?][] = [
  ["monthly_messages", "Answers per month"], ["max_documents", "Documents"], ["max_storage_bytes", "Storage", "bytes"], ["max_file_bytes", "Largest file", "bytes"],
  ["max_web_sources", "Websites"], ["rate_limit_rpm", "Questions per minute"], ["max_concurrent_chats", "Chats at once"], ["message_retention_days", "Keep messages (days)"],
];
const MB = 1_000_000;   // decimal, matching how sizes are shown everywhere else

export function Plans() {
  const list = useLoad<any[]>(() => api(`${P}/plans`), []);
  const models = useLoad<any[]>(() => api(`${P}/models`), []);
  const modelName = (id: string) => { const m = (models.data || []).find((x) => x.id === id); return m ? m.display_name || m.model_name : "Removed model"; };
  const [edit, setEdit] = useState<any>(null);
  return (
    <>
      <PageHead title="Plans and quotas" sub="Limits each workspace gets. Changes apply to every workspace on the plan right away.">
        <Button kind="primary" icon="plus" onClick={() => setEdit({ code: "", name: "", monthly_messages: 1000, max_documents: 50, max_storage_bytes: 200 * MB, max_file_bytes: 20 * MB,
          max_web_sources: 1, rate_limit_rpm: 30, max_concurrent_chats: 3, message_retention_days: 90, allows_private_processing: false, price_minor: 0, currency: "BDT", is_public: true, reranker_mode: "none" })}>New plan</Button>
      </PageHead>
      {list.error && <ErrorNote text={list.error} retry={list.reload} />}
      <div className="card">{!list.data ? <Skeleton lines={5} /> : (
        <div className="tbl-wrap"><table className="tbl sticky">
          <thead><tr><th>Plan</th><th className="r">Price</th>{PLAN_FIELDS.slice(0, 6).map(([k, l]) => <th key={k} className="r">{l}</th>)}<th>Private</th><th>Models</th><th /></tr></thead>
          <tbody>{list.data.map((p) => (
            <tr key={p.id}><td><b>{p.name}</b> <span className="faint mono">{p.code}</span>{!p.is_public && <span className="badge b-neutral plain" style={{ marginLeft: 6 }}>Hidden</span>}</td>
              <td className="r num">{p.price_minor == null ? "—" : `${(p.price_minor / 100).toLocaleString("en")} ${p.currency}`}</td>
              {PLAN_FIELDS.slice(0, 6).map(([k, , unit]) => <td key={k} className="r num">{unit === "bytes" ? fmtBytes(p[k]) : fmtInt(p[k])}</td>)}
              <td>{p.allows_private_processing ? "Yes" : "No"}</td>
              <td className="wrap">{p.model_ids?.length ? p.model_ids.map(modelName).join(" → ") : <span className="badge b-warn plain">None</span>}</td>
              <td className="r"><Button size="sm" kind="ghost" icon="edit" aria-label={`Edit ${p.name}`} title="Edit" onClick={() => setEdit(p)} /></td></tr>
          ))}</tbody>
        </table></div>
      )}</div>
      {edit && <PlanDialog plan={edit} models={models.data || []} onClose={() => setEdit(null)} onDone={() => { setEdit(null); list.reload(); }} />}
    </>
  );
}

function PlanDialog({ plan, models, onClose, onDone }: any) {
  const toast = useToast();
  const isNew = !plan.id;
  const [f, setF] = useState<any>({ ...plan, max_storage_bytes: Math.round(plan.max_storage_bytes / MB), max_file_bytes: Math.round(plan.max_file_bytes / MB), price: plan.price_minor == null ? "" : String(plan.price_minor / 100) });
  const [err, setErr] = useState<{ text: string; field?: string }>({ text: "" });
  const [busy, setBusy] = useState(false);
  const [chain, setChain] = useState<string[]>(plan.model_ids || []);
  const chainChanged = JSON.stringify(chain) !== JSON.stringify(plan.model_ids || []);
  const nameOf = (id: string) => { const m = models.find((x: any) => x.id === id); return m ? m.display_name || m.model_name : "Removed model"; };
  const body = () => {
    const out: any = { name: f.name, allows_private_processing: f.allows_private_processing, is_public: f.is_public, price_minor: f.price === "" ? null : Math.round(Number(f.price) * 100) };
    for (const [k, , unit] of PLAN_FIELDS) out[k] = unit === "bytes" ? Math.round(Number(f[k]) * MB) : Number(f[k]);
    if (isNew) Object.assign(out, { code: f.code, currency: f.currency, reranker_mode: f.reranker_mode });
    return out;
  };
  return (
    <Dialog title={isNew ? "New plan" : `Edit ${plan.name}`} onClose={onClose} footer={<><Button kind="ghost" onClick={onClose}>Cancel</Button>
      <Button kind="primary" loading={busy} onClick={async () => {
        setBusy(true); setErr({ text: "" });
        try {
          const saved = isNew ? await api(`${P}/plans`, { body: body() }) : await api(`${P}/plans/${plan.id}`, { method: "PATCH", body: body() });
          if (chainChanged) await api(`${P}/plans/${saved?.id || plan.id}/models`, { method: "PUT", body: { model_ids: chain } });
          toast(isNew ? "Plan created." : "Plan saved. Workspaces on it use the new limits now."); onDone();
        } catch (e: any) { setErr({ text: e.message, field: e.details?.fields?.[0]?.field || e.details?.field }); } finally { setBusy(false); }
      }}>{isNew ? "Create plan" : "Save plan"}</Button></>}>
      {err.text && <div className="note bad"><Icon name="alert" />{err.text}</div>}
      <div className="grid g2">
        <Field label="Name" htmlFor="pl-n"><input id="pl-n" className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        {isNew ? <Field label="Code" htmlFor="pl-c" hint="Lowercase, e.g. growth"><input id="pl-c" className="input mono" value={f.code} onChange={(e) => setF({ ...f, code: e.target.value.toLowerCase() })} /></Field>
          : <Field label="Price per month (BDT)" htmlFor="pl-p"><input id="pl-p" className="input num" inputMode="decimal" value={f.price} onChange={(e) => setF({ ...f, price: e.target.value })} /></Field>}
      </div>
      {isNew && <Field label="Price per month (BDT)" htmlFor="pl-p"><input id="pl-p" className="input num" inputMode="decimal" value={f.price} onChange={(e) => setF({ ...f, price: e.target.value })} /></Field>}
      <div className="grid g2">{PLAN_FIELDS.map(([k, l, unit]) => (
        <Field key={k} label={unit === "bytes" ? `${l} (MB)` : l} htmlFor={`pl-${k}`} error={err.field === k ? err.text : undefined}>
          <input id={`pl-${k}`} className="input num" type="number" min={0} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></Field>
      ))}</div>
      <div className="row" style={{ gap: 24, flexWrap: "wrap" }}>
        <Switch checked={f.allows_private_processing} onChange={(v) => setF({ ...f, allows_private_processing: v })} label="Allows private processing" />
        <Switch checked={f.is_public} onChange={(v) => setF({ ...f, is_public: v })} label="Offered at sign-up" />
      </div>
      <div className="stack" style={{ gap: 8 }}>
        <div><h3>Models</h3><p className="small muted">Workspaces on this plan answer with the first model. If it fails before replying, the next one is tried.</p></div>
        {chain.length === 0 && <div className="note warn"><Icon name="alert" />No models: workspaces on this plan can't answer questions.</div>}
        {chain.map((id, i) => (
          <div key={id} className="row chain-row">
            <span className="num faint" style={{ width: 18 }}>{i + 1}</span><span style={{ flex: 1 }}>{nameOf(id)}{i === 0 ? <span className="faint"> (main)</span> : ""}</span>
            <Button size="sm" kind="ghost" icon="up" aria-label={`Move ${nameOf(id)} up`} disabled={i === 0}
              onClick={() => { const c = [...chain]; [c[i - 1], c[i]] = [c[i], c[i - 1]]; setChain(c); }} />
            <Button size="sm" kind="ghost" icon="x" aria-label={`Remove ${nameOf(id)}`} onClick={() => setChain(chain.filter((x) => x !== id))} />
          </div>
        ))}
        {models.some((m: any) => !chain.includes(m.id)) && (
          <Field label="Add a model" htmlFor="pl-addm"><select id="pl-addm" className="input" value="" onChange={(e) => e.target.value && setChain([...chain, e.target.value])}>
            <option value="">Choose…</option>{models.filter((m: any) => !chain.includes(m.id)).map((m: any) => <option key={m.id} value={m.id}>{m.display_name || m.model_name} ({m.provider_name})</option>)}</select></Field>
        )}
        {models.length === 0 && <p className="small muted">Add models on the Models page first.</p>}
      </div>
    </Dialog>
  );
}

// =========================================================================================== audit log
const ACTIONS: [string, string][] = [["", "All actions"], ["tenant.", "Workspaces"], ["user.", "Users"], ["provider", "Providers and keys"], ["key.", "Keys"], ["plan.", "Plans"],
  ["model", "Models and prices"], ["subscription.", "Subscriptions"], ["settings.", "Workspace settings"], ["prompt.", "Prompts"], ["document.", "Documents"]];

export function Audit() {
  const [action, setAction] = useState("");
  const [tenant, setTenant] = useState("");
  const [rows, setRows] = useState<any[] | null>(null);
  const [more, setMore] = useState(true);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const tenants = useLoad<any>(() => api(`${P}/tenants?limit=200`), []);
  const names = useMemo(() => Object.fromEntries((tenants.data?.items || []).map((t: any) => [t.id, t.name])), [tenants.data]);
  const load = useCallback(async (before?: number) => {
    setError("");
    try {
      const qs = new URLSearchParams({ limit: "50", ...(action && { action }), ...(tenant && { tenant_id: tenant }), ...(before && { before_id: String(before) }) });
      const r = await api(`${P}/audit?${qs}`);
      setRows((prev) => (before ? [...(prev || []), ...r.items] : r.items));
      setMore(r.items.length === 50);
    } catch (e: any) { setError(e.message); }
  }, [action, tenant]);
  useEffect(() => { setRows(null); load(); }, [load]);
  return (
    <>
      <PageHead title="Audit log" sub="Every change made by admins, workspace owners and the system, newest first. Entries cannot be edited or deleted." />
      <div className="card">
        <div className="toolbar">
          <select className="input" aria-label="Action" value={action} onChange={(e) => setAction(e.target.value)}>{ACTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
          <select className="input" aria-label="Workspace" value={tenant} onChange={(e) => setTenant(e.target.value)}>
            <option value="">All workspaces</option>{(tenants.data?.items || []).map((t: any) => <option key={t.id} value={t.id}>{t.name}</option>)}</select>
        </div>
        {error && <div className="bd"><ErrorNote text={error} retry={() => load()} /></div>}
        {!rows ? <Skeleton lines={8} /> : rows.length === 0 ? <Empty icon="list" title="Nothing recorded">No entries match these filters.</Empty> : (
          <div className="tbl-wrap"><table className="tbl sticky">
            <thead><tr><th>When</th><th>Action</th><th>Who</th><th>Workspace</th><th>Target</th><th /></tr></thead>
            <tbody>{rows.flatMap((a) => {
              const has = a.before || a.after;
              const row = (
                <tr key={a.id}>
                  <td className="muted" title={a.occurred_at}>{fmtAgo(a.occurred_at)}</td>
                  <td className="mono">{a.action}</td>
                  <td>{a.actor_email || <span className="faint">{a.actor_kind}</span>}</td>
                  <td>{a.tenant_id ? names[a.tenant_id] || <span className="mono faint">{a.tenant_id.slice(0, 8)}</span> : <span className="faint">platform</span>}</td>
                  <td className="small">{a.target_type}{a.target_id ? <span className="mono faint" title={String(a.target_id)}> {String(a.target_id).length > 12 ? `…${String(a.target_id).slice(-8)}` : a.target_id}</span> : ""}</td>
                  <td className="r">{has && <Button size="sm" kind="ghost" aria-expanded={open === a.id} onClick={() => setOpen(open === a.id ? null : a.id)}>{open === a.id ? "Hide" : "Changes"}</Button>}</td>
                </tr>
              );
              return open === a.id ? [row, (
                <tr key={`${a.id}-d`}><td colSpan={6}><div className="diff">
                  <div><div className="small muted">Before</div><pre className="json">{a.before ? JSON.stringify(a.before, null, 2) : "—"}</pre></div>
                  <div><div className="small muted">After</div><pre className="json">{a.after ? JSON.stringify(a.after, null, 2) : "—"}</pre></div>
                </div><div className="small faint" style={{ marginTop: 6 }}>Request {a.request_id || "—"}</div></td></tr>
              )] : [row];
            })}</tbody>
          </table>
            {more && <div className="bd" style={{ textAlign: "center" }}><Button onClick={() => load(rows[rows.length - 1].id)}>Load older entries</Button></div>}
          </div>
        )}
      </div>
    </>
  );
}

export { fmtMs };
