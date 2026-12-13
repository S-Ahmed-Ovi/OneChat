import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "../shared/tokens.css";
import "./console.css";
import { api, login, logout, onSignedOut, refresh, setToken } from "./api";
import { Account, ForceChangePassword } from "./pages-account";
import { AdminOverview, Audit, Models, Plans, Providers, Users, Workspaces } from "./pages-admin";
import { Branding, Playground, Prompts, Vocabulary, WidgetKeys } from "./pages-assistant";
import { Documents, Faqs, Overview, WebSources } from "./pages-knowledge";
import { Button, Field, Icon, Toasts } from "./ui";

const NAV: { grp?: string; id: string; label: string; icon: string }[] = [
  { id: "overview", label: "Overview", icon: "home" },
  { grp: "Knowledge", id: "documents", label: "Documents", icon: "file" },
  { id: "websites", label: "Websites", icon: "globe" },
  { id: "faqs", label: "FAQs", icon: "zap" },
  { id: "vocabulary", label: "Vocabulary", icon: "layers" },
  { grp: "Assistant", id: "playground", label: "Playground", icon: "message" },
  { id: "prompts", label: "Assistant style", icon: "sliders" },
  { id: "branding", label: "Branding", icon: "palette" },
  { id: "widget", label: "Website chat", icon: "key" },
];
const ADMIN_NAV: { id: string; label: string; icon: string }[] = [
  { id: "admin", label: "Health and cost", icon: "activity" },
  { id: "admin/workspaces", label: "Workspaces", icon: "inbox" },
  { id: "admin/users", label: "Users", icon: "users" },
  { id: "admin/providers", label: "Providers and keys", icon: "key" },
  { id: "admin/models", label: "Models", icon: "cpu" },
  { id: "admin/plans", label: "Plans", icon: "layers" },
  { id: "admin/audit", label: "Audit log", icon: "list" },
];

function useHash(): [string, URLSearchParams] {
  const read = () => {
    const raw = location.hash.replace(/^#\/?/, "") || "overview";
    const [page, qs] = raw.split("?");
    return [page, new URLSearchParams(qs || "")] as [string, URLSearchParams];
  };
  const [v, setV] = useState(read);
  useEffect(() => {
    const on = () => setV(read());
    addEventListener("hashchange", on);
    return () => removeEventListener("hashchange", on);
  }, []);
  return v;
}

const go = (h: string) => { location.hash = `/${h}`; };

function Wordmark() {
  return (
    <svg className="wm" viewBox="0 0 40 37" width="28" height="26" role="img" aria-label="OneChat">
      <g transform="translate(2 4) scale(1)">
        <circle cx="17" cy="13.5" r="9" fill="none" stroke="var(--brand)" strokeWidth="4.5" />
        <path d="M9.2 18 C6.5 22.5 6.8 27 10.8 28.4" fill="none" stroke="var(--brand)" strokeWidth="4.5" />
        <circle cx="12.4" cy="28.5" r="2.7" fill="var(--brand)" /><circle cx="17" cy="13.5" r="3" fill="var(--brand)" />
      </g>
    </svg>
  );
}

function Login({ onDone, onSwitch }: { onDone: () => void; onSwitch: (v: string) => void }) {
  const [email, setEmail] = useState("");
  const [pw, setPw] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [forgot, setForgot] = useState(false);
  return (
    <div className="login">
      <form onSubmit={async (e) => {
        e.preventDefault(); setBusy(true); setErr("");
        try { await login(email, pw); onDone(); } catch (x: any) { setErr(x.message); } finally { setBusy(false); }
      }}>
        <div className="row"><Wordmark /><h1 style={{ fontSize: 22 }}>OneChat</h1></div>
        <p className="muted">Sign in to manage your assistant.</p>
        {err && <div className="note bad" role="alert"><Icon name="alert" />{err}</div>}
        <Field label="Email" htmlFor="l-e"><input id="l-e" className="input" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
        <Field label="Password" htmlFor="l-p"><input id="l-p" className="input" type="password" autoComplete="current-password" required value={pw} onChange={(e) => setPw(e.target.value)} /></Field>
        <Button kind="primary" type="submit" loading={busy}>Sign in</Button>
        <div className="login-links"><button type="button" className="linkish" aria-expanded={forgot} onClick={() => setForgot(!forgot)}>Forgot your password?</button>
          <a href="#/signup" onClick={(e) => { e.preventDefault(); onSwitch("signup"); }}>Create a workspace</a></div>
        {forgot && <div className="note" role="status"><Icon name="key" />Ask your OneChat administrator to reset it. They will give you a temporary password, and you choose a new one when you sign in.</div>}
      </form>
    </div>
  );
}

const SELF_SERVE = ["free", "starter", "growth"];   // the plans a business can pick itself (others are arranged with you)

function Signup({ onDone, onSwitch }: { onDone: () => void; onSwitch: (v: string) => void }) {
  const [f, setF] = useState({ company: "", full_name: "", email: "", password: "", plan: "free", locale: "en", accept: false });
  const [notice, setNotice] = useState<{ version: number | null; body: string } | null>(null);
  const [showNotice, setShowNotice] = useState(false);
  const [err, setErr] = useState<{ text: string; field?: string }>({ text: "" });
  const [busy, setBusy] = useState(false);
  const [plans, setPlans] = useState<[string, string][]>([["free", "Free"], ["starter", "Starter"], ["growth", "Growth"]]);
  useEffect(() => { api(`/v1/legal/processing-notice?lang=${f.locale}`).then(setNotice).catch(() => setNotice({ version: null, body: "" })); }, [f.locale]);
  useEffect(() => {
    api<any[]>("/v1/public/plans").then((ps) => {
      const pick = ps.filter((p) => SELF_SERVE.includes(p.code)).map((p) => [p.code, p.name] as [string, string]);
      if (pick.length) setPlans(pick);
    }).catch(() => { /* keep the defaults */ });
    const want = new URLSearchParams(location.hash.split("?")[1] || "").get("plan");
    if (want && SELF_SERVE.includes(want)) setF((x) => ({ ...x, plan: want }));
  }, []);
  const fe = (k: string) => (err.field === k ? err.text : undefined);
  return (
    <div className="login">
      <form onSubmit={async (e) => {
        e.preventDefault(); setErr({ text: "" });
        if (!notice?.version) { setErr({ text: "The data-processing notice could not be loaded. Reload the page and try again." }); return; }
        setBusy(true);
        try {
          const r = await api("/v1/auth/register", { body: { company: f.company, full_name: f.full_name, email: f.email, password: f.password, plan: f.plan,
            locale: f.locale, notice_version: notice.version, accept_notice: f.accept } });
          setToken(r.access_token); history.replaceState(null, "", "/app/"); onDone();
        } catch (x: any) { setErr({ text: x.message, field: x.details?.fields?.[0]?.field || x.details?.field }); } finally { setBusy(false); }
      }}>
        <div className="row"><Wordmark /><h1 style={{ fontSize: 22 }}>Create a workspace</h1></div>
        <p className="muted">Set up an assistant for your business. A OneChat admin reviews each new workspace before it goes live.</p>
        {err.text && !err.field && <div className="note bad" role="alert"><Icon name="alert" />{err.text}</div>}
        <Field label="Business name" htmlFor="s-c" error={fe("company")}><input id="s-c" className="input" required minLength={2} autoComplete="organization" value={f.company} onChange={(e) => setF({ ...f, company: e.target.value })} /></Field>
        <Field label="Your name" htmlFor="s-n" error={fe("full_name")}><input id="s-n" className="input" required autoComplete="name" value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></Field>
        <Field label="Work email" htmlFor="s-e" error={fe("email")}><input id="s-e" className="input" type="email" required autoComplete="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
        <Field label="Password" htmlFor="s-p" hint="At least 10 characters" error={fe("password")}><input id="s-p" className="input" type="password" required minLength={10} autoComplete="new-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></Field>
        <div className="grid g2">
          <Field label="Plan" htmlFor="s-pl" error={fe("plan")}><select id="s-pl" className="input" value={f.plan} onChange={(e) => setF({ ...f, plan: e.target.value })}>
            {plans.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
          <Field label="Language" htmlFor="s-l"><select id="s-l" className="input" value={f.locale} onChange={(e) => setF({ ...f, locale: e.target.value })}>
            <option value="en">English</option><option value="bn">বাংলা</option></select></Field>
        </div>
        <div className="stack" style={{ gap: 8 }}>
          <label className="check"><input type="checkbox" checked={f.accept} onChange={(e) => setF({ ...f, accept: e.target.checked })} required />
            <span>I accept the data-processing notice</span></label>
          <button type="button" className="linkish" aria-expanded={showNotice} onClick={() => setShowNotice(!showNotice)}>{showNotice ? "Hide the notice" : "Read the notice"}</button>
          {showNotice && <div className="notice-text" lang={f.locale}>{notice?.body || "Loading…"}</div>}
          {fe("accept_notice") && <div className="small" style={{ color: "var(--danger)" }}>{fe("accept_notice")}</div>}
        </div>
        <Button kind="primary" type="submit" loading={busy} disabled={!f.accept}>Create workspace</Button>
        <div className="login-links"><span className="muted">Already have an account?</span>
          <a href="/app/" onClick={(e) => { e.preventDefault(); onSwitch("login"); }}>Sign in</a></div>
      </form>
    </div>
  );
}

function SignedOut({ onDone }: { onDone: () => void }) {
  const [view, setView] = useState(location.hash.startsWith("#/signup") ? "signup" : "login");
  const go = (v: string) => { history.replaceState(null, "", v === "login" ? "/app/" : `/app/#/${v}`); setView(v); };
  if (view === "signup") return <Signup onDone={onDone} onSwitch={go} />;
  return <Login onDone={onDone} onSwitch={go} />;
}

const STATUS_LABEL: Record<string, string> = { active: "Active", pending: "Awaiting approval", rejected: "Not approved", suspended: "Suspended" };

function Shell({ me, onOut, reload }: { me: any; onOut: () => void; reload: () => void }) {
  const [rawPage, query] = useHash();
  const ms = me.memberships || [];
  const isAdmin = Boolean(me.user.is_platform_admin);
  const page = rawPage === "overview" && ms.length === 0 && isAdmin ? "admin" : rawPage;
  const [tid, setTid] = useState<string>(() => localStorage.getItem("oc:tenant") || ms[0]?.tenant_id || "");
  const [menu, setMenu] = useState(false);
  const [theme, setTheme] = useState(() => localStorage.getItem("oc:theme") || "light");
  useEffect(() => { document.documentElement.dataset.theme = theme; localStorage.setItem("oc:theme", theme); }, [theme]);
  useEffect(() => { if (tid) localStorage.setItem("oc:tenant", tid); setMenu(false); }, [tid, page]);
  const m = ms.find((x: any) => x.tenant_id === tid) || ms[0];
  const adminPage = page === "admin" || page.startsWith("admin/");
  if (!m && !isAdmin) {
    return <div className="login"><div className="card bd" style={{ maxWidth: 420 }}><h2>No workspace yet</h2><p className="muted" style={{ marginTop: 8 }}>Your account is not part of a workspace. Ask the owner to invite you, or register a new workspace.</p><Button style={{ marginTop: 16 }} onClick={onOut}>Sign out</Button></div></div>;
  }
  const id = m?.tenant_id;
  const body = (() => {
    if (page === "account") return <Account me={me} onChanged={reload} />;
    if (adminPage) {
      if (!isAdmin) return <div className="note bad"><Icon name="shield" />Only platform admins can open this page.</div>;
      switch (page) {
        case "admin/workspaces": return <Workspaces query={query} />;
        case "admin/users": return <Users me={me} />;
        case "admin/providers": return <Providers />;
        case "admin/models": return <Models />;
        case "admin/plans": return <Plans />;
        case "admin/audit": return <Audit />;
        default: return <AdminOverview go={go} />;
      }
    }
    if (!m) return <AdminOverview go={go} />;
    if (m.status === "rejected" || m.status === "suspended") {
      return (
        <div className="card bd" style={{ maxWidth: 560 }}>
          <h2>{m.status === "rejected" ? "This workspace was not approved" : "This workspace is suspended"}</h2>
          {m.status_reason && <p style={{ marginTop: 8 }}><b>Reason:</b> {m.status_reason}</p>}
          <p className="muted" style={{ marginTop: 8 }}>{m.status === "rejected"
            ? "Contact the OneChat team if you think this is a mistake."
            : "The chat on your website is paused. Contact the OneChat team to reactivate it."}</p>
        </div>
      );
    }
    if (m.status !== "active" && page !== "overview") {
      return <div className="note warn"><Icon name="clock" />This workspace is waiting for approval. You can look around; changes unlock once it is approved.</div>;
    }
    switch (page) {
      case "documents": return <Documents tid={id} />;
      case "websites": return <WebSources tid={id} />;
      case "faqs": return <Faqs tid={id} query={query} />;
      case "vocabulary": return <Vocabulary tid={id} />;
      case "playground": return <Playground tid={id} query={query} />;
      case "prompts": return <Prompts tid={id} go={go} />;
      case "branding": return <Branding tid={id} />;
      case "widget": return <WidgetKeys tid={id} />;
      default: return <Overview tid={id} go={go} />;
    }
  })();
  const title = m ? m.name : "OneChat";
  return (
    <div className="shell">
      <div className="topbar"><Button kind="ghost" className="icon" icon="menu" aria-label="Menu" aria-expanded={menu} onClick={() => setMenu(!menu)} /><b>{adminPage ? "Platform" : title}</b></div>
      {menu && <div className="side-scrim" onClick={() => setMenu(false)} />}
      <aside className={`side${menu ? " open" : ""}`} aria-label="Main">
        <div className="ws">
          {m ? <div className="mark" aria-hidden="true">{(m.name || "?")[0].toUpperCase()}</div> : <Wordmark />}
          <div style={{ minWidth: 0 }}>
            {ms.length > 1 ? (
              <select aria-label="Workspace" value={id} onChange={(e) => { setTid(e.target.value); if (adminPage) go("overview"); }}>{ms.map((x: any) => <option key={x.tenant_id} value={x.tenant_id}>{x.name}</option>)}</select>
            ) : <b title={title}>{title}</b>}
            <span>{m ? `${m.role === "tenant_admin" ? "Admin" : "Viewer"} · ${STATUS_LABEL[m.status] || m.status}` : "Platform admin"}</span>
          </div>
        </div>
        <nav className="nav">
          {m && NAV.map((n) => (
            <div key={n.id} style={{ display: "contents" }}>
              {n.grp && <div className="grp">{n.grp}</div>}
              <a href={`#/${n.id}`} aria-current={page === n.id ? "page" : undefined}><Icon name={n.icon} />{n.label}</a>
            </div>
          ))}
          {isAdmin && <div className="grp">Platform</div>}
          {isAdmin && ADMIN_NAV.map((n) => (
            <a key={n.id} href={`#/${n.id}`} aria-current={page === n.id ? "page" : undefined}><Icon name={n.icon} />{n.label}</a>
          ))}
        </nav>
        <div className="foot">
          <div className="who"><span className="muted" style={{ overflow: "hidden", textOverflow: "ellipsis" }} title={me.user.email}>{me.user.email}</span>
            <Button kind="ghost" size="sm" className="icon" icon={theme === "dark" ? "sun" : "moon"} aria-label={theme === "dark" ? "Light theme" : "Dark theme"} onClick={() => setTheme(theme === "dark" ? "light" : "dark")} /></div>
          <div className="row" style={{ gap: 4 }}>
            <a className="btn ghost sm" href="#/account" aria-current={page === "account" ? "page" : undefined}><Icon name="user" size="sm" />Account</a>
            <Button kind="ghost" size="sm" icon="out" onClick={async () => { await logout(); onOut(); }}>Sign out</Button>
          </div>
        </div>
      </aside>
      <main className="main" key={`${id || ""}:${page}?${query.toString()}`}>{body}</main>
    </div>
  );
}

function App() {
  const [me, setMe] = useState<any>(undefined);
  const load = async () => {
    try { setMe(await api("/v1/me")); } catch { setMe(null); }
  };
  useEffect(() => {
    (async () => { if (await refresh()) await load(); else setMe(null); })();
    return onSignedOut(() => setMe(null));
  }, []);
  if (me === undefined) return <div className="login"><div className="sk" style={{ width: 280 }}><i /><i /><i /></div></div>;
  if (me && me.user.must_change_password) {
    return <ForceChangePassword me={me} onDone={load} onOut={async () => { await logout(); setMe(null); }} />;
  }
  return <Toasts>{me ? <Shell me={me} onOut={() => setMe(null)} reload={load} /> : <SignedOut onDone={load} />}</Toasts>;
}

createRoot(document.getElementById("root")!).render(<App />);
