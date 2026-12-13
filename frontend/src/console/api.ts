/** Console API client: bearer access token in memory, refresh token in an HttpOnly cookie (path /v1/auth). */

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details: any = {}) {
    super(message);
  }
}

let token = "";
let refreshing: Promise<boolean> | null = null;
const listeners = new Set<() => void>();

export const onSignedOut = (fn: () => void) => { listeners.add(fn); return () => listeners.delete(fn); };
export const setToken = (t: string) => { token = t; };
export const hasToken = () => Boolean(token);
export const getToken = () => token;

export async function refresh(): Promise<boolean> {
  if (!refreshing) {
    refreshing = (async () => {
      try {
        const r = await fetch("/v1/auth/refresh", { method: "POST", credentials: "include", headers: { "X-Requested-With": "onechat" } });
        if (!r.ok) return false;
        token = (await r.json()).access_token;
        return true;
      } catch {
        return false;
      } finally {
        setTimeout(() => { refreshing = null; }, 0);
      }
    })();
  }
  return refreshing;
}

async function toError(r: Response): Promise<ApiError> {
  try {
    const b = await r.json();
    return new ApiError(r.status, b?.error?.code || "http_error", b?.error?.message || "Request failed.", b?.error?.details || {});
  } catch {
    return new ApiError(r.status, "http_error", r.status >= 500 ? "The server had a problem. Try again." : "Request failed.");
  }
}

export interface Req { method?: string; body?: unknown; raw?: BodyInit; headers?: Record<string, string>; signal?: AbortSignal }

export async function request(path: string, opts: Req = {}, retry = true): Promise<Response> {
  const headers: Record<string, string> = { ...(opts.headers || {}) };
  if (token) headers.Authorization = `Bearer ${token}`;
  let body: BodyInit | undefined = opts.raw;
  if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  const r = await fetch(path, { method: opts.method || (body ? "POST" : "GET"), headers, body, credentials: "include", signal: opts.signal });
  if (r.status === 401 && retry && path !== "/v1/auth/login") {
    if (await refresh()) return request(path, opts, false);
    listeners.forEach((fn) => fn());
  }
  if (!r.ok) throw await toError(r);
  return r;
}

export async function api<T = any>(path: string, opts: Req = {}): Promise<T> {
  const r = await request(path, opts);
  if (r.status === 204) return undefined as T;
  return r.json();
}

export async function login(email: string, password: string) {
  const r = await api("/v1/auth/login", { body: { email, password } });
  token = r.access_token;
  return r;
}

export async function logout() {
  try { await fetch("/v1/auth/logout", { method: "POST", credentials: "include", headers: { "X-Requested-With": "onechat" } }); } catch { /* offline */ }
  token = "";
  listeners.forEach((fn) => fn());
}

/** POST that answers with server-sent events. */
export async function sse(path: string, body: unknown, onEvent: (e: any) => void, signal?: AbortSignal): Promise<void> {
  const r = await request(path, { body, signal });
  const reader = r.body!.getReader();
  const dec = new TextDecoder();
  let buf = "";
  const flush = (final = false) => {
    const parts = buf.split("\n\n");
    buf = final ? "" : parts.pop() || "";
    for (const p of parts) {
      const data = p.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trim()).join("\n");
      if (data) { try { onEvent(JSON.parse(data)); } catch { /* skip */ } }
    }
  };
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    flush();
  }
  buf += "\n\n";
  flush(true);
}

export const t = (tid: string) => `/v1/tenants/${tid}`;

/** Download a protected file (zip export) through fetch, so the bearer token is sent. */
export async function download(path: string, fallbackName: string): Promise<void> {
  const r = await request(path);
  const name = /filename="([^"]+)"/.exec(r.headers.get("content-disposition") || "")?.[1] || fallbackName;
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}
