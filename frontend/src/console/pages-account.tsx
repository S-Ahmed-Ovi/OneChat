/** Account: your name, language and password. Also the screen shown after an admin issues a temporary password. */
import { useState } from "react";
import { api, setToken } from "./api";
import { PageHead } from "./pages-knowledge";
import { Button, Field, Icon, useToast } from "./ui";

function PasswordForm({ submitLabel, currentLabel, onDone }: { submitLabel: string; currentLabel: string; onDone: (r: any) => void }) {
  const [f, setF] = useState({ current: "", next: "", again: "" });
  const [err, setErr] = useState<{ text: string; field?: string }>({ text: "" });
  const [busy, setBusy] = useState(false);
  const mismatch = f.again !== "" && f.again !== f.next;
  const fe = (k: string) => (err.field === k ? err.text : undefined);
  return (
    <form className="stack" style={{ gap: 14 }} onSubmit={async (e) => {
      e.preventDefault();
      if (mismatch) return;
      setBusy(true); setErr({ text: "" });
      try {
        const r = await api("/v1/me/password", { body: { current_password: f.current, new_password: f.next } });
        setToken(r.access_token);
        setF({ current: "", next: "", again: "" });
        onDone(r);
      } catch (x: any) { setErr({ text: x.message, field: x.details?.field }); } finally { setBusy(false); }
    }}>
      {err.text && !err.field && <div className="note bad" role="alert"><Icon name="alert" />{err.text}</div>}
      <Field label={currentLabel} htmlFor="pw-c" error={fe("current_password")}>
        <input id="pw-c" className="input" type="password" required autoComplete="current-password" value={f.current} onChange={(e) => setF({ ...f, current: e.target.value })} /></Field>
      <Field label="New password" htmlFor="pw-n" hint="At least 10 characters" error={fe("new_password")}>
        <input id="pw-n" className="input" type="password" required minLength={10} autoComplete="new-password" value={f.next} onChange={(e) => setF({ ...f, next: e.target.value })} /></Field>
      <Field label="New password again" htmlFor="pw-a" error={mismatch ? "The two new passwords are different." : undefined}>
        <input id="pw-a" className="input" type="password" required autoComplete="new-password" value={f.again} onChange={(e) => setF({ ...f, again: e.target.value })} /></Field>
      <div><Button kind="primary" type="submit" loading={busy} disabled={mismatch}>{submitLabel}</Button></div>
    </form>
  );
}

/** Full-screen step after signing in with an admin-issued temporary password. */
export function ForceChangePassword({ me, onDone, onOut }: { me: any; onDone: () => void; onOut: () => void }) {
  return (
    <div className="login">
      <div className="card bd" style={{ width: "min(420px, 100%)" }}>
        <h1 style={{ fontSize: 22 }}>Choose a new password</h1>
        <p className="muted" style={{ margin: "8px 0 16px" }}>
          You signed in as {me.user.email} with a temporary password from your administrator. Set your own password to continue.
        </p>
        <PasswordForm submitLabel="Save and continue" currentLabel="Temporary password" onDone={onDone} />
        <div className="login-links" style={{ marginTop: 16 }}>
          <a href="/app/" onClick={(e) => { e.preventDefault(); onOut(); }}>Sign out</a>
        </div>
      </div>
    </div>
  );
}

export function Account({ me, onChanged }: { me: any; onChanged: () => void }) {
  const toast = useToast();
  const [f, setF] = useState({ full_name: me.user.full_name || "", locale: me.user.locale || "en" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const dirty = f.full_name !== (me.user.full_name || "") || f.locale !== (me.user.locale || "en");
  return (
    <>
      <PageHead title="Account" sub={me.user.email} />
      <div className="grid g2" style={{ alignItems: "start" }}>
        <div className="card">
          <div className="hd"><div><h2>Your details</h2><p>Shown to your team and in the audit log.</p></div></div>
          <form className="bd stack" style={{ gap: 14 }} onSubmit={async (e) => {
            e.preventDefault(); setBusy(true); setErr("");
            try { await api("/v1/me", { method: "PATCH", body: f }); toast("Details saved."); onChanged(); }
            catch (x: any) { setErr(x.message); } finally { setBusy(false); }
          }}>
            {err && <div className="note bad" role="alert"><Icon name="alert" />{err}</div>}
            <Field label="Name" htmlFor="ac-n"><input id="ac-n" className="input" required maxLength={120} autoComplete="name" value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></Field>
            <Field label="Language" htmlFor="ac-l"><select id="ac-l" className="input" value={f.locale} onChange={(e) => setF({ ...f, locale: e.target.value })}>
              <option value="en">English</option><option value="bn">বাংলা</option></select></Field>
            <div><Button kind="primary" type="submit" loading={busy} disabled={!dirty}>Save details</Button></div>
          </form>
        </div>
        <div className="card">
          <div className="hd"><div><h2>Password</h2><p>Changing it signs you out on your other devices.</p></div></div>
          <div className="bd"><PasswordForm submitLabel="Change password" currentLabel="Current password" onDone={() => toast("Password changed.")} /></div>
        </div>
      </div>
      <p className="small muted" style={{ marginTop: 16 }}>
        Forgot a password? A OneChat platform admin can issue a temporary one from the Users page.
      </p>
    </>
  );
}
