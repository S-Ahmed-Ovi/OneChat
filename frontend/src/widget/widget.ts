import { icon } from "./icons";
import { render } from "./md";
import { HttpError, readError, stream, type StreamEvent } from "./sse";
import { CSS } from "./styles";

export type Lang = "bn" | "en";
type Strings = Record<string, string>;

export interface WidgetConfig {
  bot_name: string;
  brand_color: string;
  on_brand: string;
  link_color?: string;
  position: "bottom-right" | "bottom-left";
  show_powered_by: boolean;
  logo_url?: string | null;
  avatar_url?: string | null;
  default_language: Lang;
  welcome: Record<Lang, string>;
  suggestions: Record<Lang, string[]>;
  ui: Record<Lang, Strings>;
}

export interface Options {
  key: string;
  api: string;
  lang?: Lang;
  /** Render inside this element instead of floating (console preview). No network calls when `config` is given. */
  mount?: HTMLElement;
  config?: WidgetConfig;
  sample?: boolean;
}

interface Source { id?: number; title?: string; section?: string; page?: number; url?: string; cited?: boolean }
interface Saved { role: "me" | "bot"; text: string; sources?: Source[]; mid?: string | null; notice?: boolean }

// Minimal strings so the launcher has an accessible name before the config arrives.
const BOOT: Record<Lang, Strings> = {
  en: { open: "Open chat", close: "Close chat", error: "Something went wrong. Try again." },
  bn: { open: "চ্যাট খুলুন", close: "চ্যাট বন্ধ করুন", error: "কিছু একটা সমস্যা হয়েছে। আবার চেষ্টা করুন।" },
};
const MAX_SAVED = 40;
const BN = /[ঀ-৿]/;

function h<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function store(kind: "local" | "session"): Storage | null {
  try {
    const s = kind === "local" ? window.localStorage : window.sessionStorage;
    const k = "oc:probe";
    s.setItem(k, "1");
    s.removeItem(k);
    return s;
  } catch {
    return null; // storage blocked (privacy mode, sandboxed iframe): the widget still works for this page view
  }
}

function plain(md: string): string {
  return md.replace(/\[S\d+(?:\s*[,;]\s*S?\d+)*\]/g, "").replace(/[*_`#>|]/g, "").replace(/\s+/g, " ").trim();
}

export class Widget {
  readonly host: HTMLElement;
  private shadow: ShadowRoot;
  private root: HTMLDivElement;
  private launcher?: HTMLButtonElement;
  private panel?: HTMLDivElement;
  private log!: HTMLDivElement;
  private sugs!: HTMLDivElement;
  private input!: HTMLTextAreaElement;
  private sendBtn!: HTMLButtonElement;
  private langBtn!: HTMLButtonElement;
  private live!: HTMLDivElement;
  private cfg?: WidgetConfig;
  private lang: Lang;
  private token = "";
  private tokenExp = 0;
  private conversationId: string | null = null;
  private saved: Saved[] = [];
  private busy = false;
  private abort?: AbortController;
  private keyHandler = (e: KeyboardEvent) => this.onKey(e);
  private ready: Promise<boolean>;

  constructor(private opts: Options) {
    this.lang = opts.lang ?? ((navigator.language || "").toLowerCase().startsWith("bn") ? "bn" : "en");
    this.host = document.createElement("div");
    this.host.setAttribute("data-onechat", "");
    this.shadow = this.host.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = CSS;
    this.root = h("div", "oc-root");
    this.shadow.append(style, this.root);
    if (opts.mount) {
      this.host.style.cssText = "position:relative;inset:auto;z-index:auto;display:block;width:100%;height:100%";
      opts.mount.append(this.host);
      this.cfg = opts.config;
      this.ready = Promise.resolve(Boolean(this.cfg));
      if (this.cfg) {
        this.applyTheme();
        this.buildPanel(true);
        if (opts.sample) this.sample();
      }
      return;
    }
    document.body.append(this.host);
    this.buildLauncher();
    this.restore();
    this.ready = this.loadConfig();
  }

  // ------------------------------------------------------------------------------------ public API
  async open(): Promise<void> {
    if (this.opts.mount) return;
    if (!(await this.ready)) return;
    if (!this.panel) this.buildPanel(false);
    this.panel!.hidden = false;
    this.launcher?.setAttribute("aria-expanded", "true");
    document.addEventListener("keydown", this.keyHandler, true);
    loadFonts(this.opts.api);
    requestAnimationFrame(() => this.input.focus({ preventScroll: true }));
    this.scrollDown();
  }

  close(): void {
    if (!this.panel || this.opts.mount) return;
    this.panel.hidden = true;
    this.launcher?.setAttribute("aria-expanded", "false");
    document.removeEventListener("keydown", this.keyHandler, true);
    this.launcher?.focus();
  }

  toggle(): void {
    if (this.panel && !this.panel.hidden) this.close();
    else void this.open();
  }

  setLanguage(lang: Lang): void {
    if (lang !== "bn" && lang !== "en") return;
    this.lang = lang;
    store("local")?.setItem("oc:lang", lang);
    this.relabel();
  }

  newChat(): void {
    this.abort?.abort();
    this.conversationId = null;
    this.saved = [];
    this.persist();
    if (this.panel) {
      this.log.replaceChildren();
      this.welcome();
    }
  }

  /** Console preview: swap the configuration and redraw. */
  update(cfg: WidgetConfig, lang?: Lang): void {
    this.cfg = cfg;
    if (lang) this.lang = lang;
    this.applyTheme();
    if (this.panel) {
      this.panel.remove();
      this.panel = undefined;
      this.buildPanel(Boolean(this.opts.mount));
      if (this.opts.sample) this.sample();
    }
  }

  destroy(): void {
    this.abort?.abort();
    document.removeEventListener("keydown", this.keyHandler, true);
    this.host.remove();
  }

  // ------------------------------------------------------------------------------------ setup
  private t(k: string): string {
    return this.cfg?.ui?.[this.lang]?.[k] ?? BOOT[this.lang][k] ?? this.cfg?.ui?.en?.[k] ?? BOOT.en[k] ?? k;
  }

  private async loadConfig(): Promise<boolean> {
    try {
      const res = await fetch(`${this.opts.api}/v1/widget/config?key=${encodeURIComponent(this.opts.key)}`, {
        credentials: "omit",
      });
      if (!res.ok) throw await readError(res);
      this.cfg = (await res.json()) as WidgetConfig;
    } catch (err) {
      // Not allowed on this site, or the service is unreachable: show nothing rather than a broken launcher.
      const code = err instanceof HttpError ? err.code : "network";
      console.warn(`OneChat: the chat is not available here (${code}).`);
      this.host.remove();
      return false;
    }
    const savedLang = store("local")?.getItem("oc:lang") as Lang | null;
    if (!this.opts.lang) this.lang = savedLang === "bn" || savedLang === "en" ? savedLang : this.cfg.default_language;
    this.applyTheme();
    this.relabel();
    return true;
  }

  private applyTheme(): void {
    const c = this.cfg;
    if (!c) return;
    const s = this.host.style;
    s.setProperty("--oc-brand", c.brand_color);
    s.setProperty("--oc-on-brand", c.on_brand);
    s.setProperty("--oc-link", c.link_color || c.brand_color);
    this.host.classList.toggle("oc-left", c.position === "bottom-left");
  }

  private buildLauncher(): void {
    const b = h("button", "oc-launch");
    b.type = "button";
    b.setAttribute("aria-expanded", "false");
    b.setAttribute("aria-label", this.t("open"));
    b.append(icon("message", "oc-i lg"));
    b.addEventListener("click", () => this.toggle());
    this.launcher = b;
    this.root.append(b);
  }

  private relabel(): void {
    this.root.lang = this.lang;
    this.launcher?.setAttribute("aria-label", this.t("open"));
    if (!this.panel) return;
    this.input.placeholder = this.t("placeholder");
    this.input.setAttribute("aria-label", this.t("placeholder"));
    this.sendBtn.setAttribute("aria-label", this.t(this.busy ? "stop" : "send"));
    this.langBtn.textContent = this.lang === "bn" ? "EN" : "বাং";
    this.langBtn.setAttribute("aria-label", `${this.t("language")}: ${this.lang === "bn" ? "English" : "বাংলা"}`);
    this.langBtn.lang = this.lang === "bn" ? "en" : "bn";
    this.shadow.querySelectorAll<HTMLElement>("[data-t]").forEach((e) => {
      const k = e.dataset.t!;
      if (e.dataset.attr) e.setAttribute(e.dataset.attr, this.t(k));
      else e.textContent = this.t(k);
    });
    if (this.saved.length === 0) {
      this.log.replaceChildren();
      this.welcome();
    } else this.renderSuggestions();
  }

  private buildPanel(inline: boolean): void {
    const c = this.cfg!;
    const p = h("div", inline ? "oc-panel oc-inline" : "oc-panel");
    p.setAttribute("role", "dialog");
    p.setAttribute("aria-label", c.bot_name);
    p.hidden = !inline;

    const head = h("div", "oc-head");
    const av = h("div", "oc-av");
    const img = c.avatar_url || c.logo_url;
    if (img) {
      const i = h("img");
      i.alt = "";
      i.src = img;
      av.append(i);
    } else av.textContent = (c.bot_name.trim()[0] || "?").toUpperCase();
    const title = h("div", "oc-title");
    title.append(h("b", undefined, c.bot_name));
    const sub = h("span");
    sub.dataset.t = "subtitle";
    title.append(sub);
    this.langBtn = h("button", "oc-ib oc-lang");
    this.langBtn.type = "button";
    this.langBtn.addEventListener("click", () => this.setLanguage(this.lang === "bn" ? "en" : "bn"));
    const fresh = h("button", "oc-ib");
    fresh.type = "button";
    fresh.dataset.t = "new_chat";
    fresh.dataset.attr = "aria-label";
    fresh.title = this.t("new_chat");
    fresh.append(icon("refresh", "oc-i sm"));
    fresh.addEventListener("click", () => this.newChat());
    head.append(av, title, this.langBtn, fresh);
    if (!inline) {
      const x = h("button", "oc-ib");
      x.type = "button";
      x.dataset.t = "close";
      x.dataset.attr = "aria-label";
      x.append(icon("x"));
      x.addEventListener("click", () => this.close());
      head.append(x);
    }

    this.log = h("div", "oc-log");
    this.log.setAttribute("role", "log");
    this.log.setAttribute("aria-live", "off");          // streaming text is announced once, on completion
    this.live = h("div", "oc-sr");
    this.live.setAttribute("aria-live", "polite");
    this.sugs = h("div", "oc-sugs");

    const comp = h("form", "oc-comp");
    this.input = h("textarea");
    this.input.rows = 1;
    this.input.maxLength = 1000;
    this.input.enterKeyHint = "send";
    this.input.addEventListener("input", () => this.autosize());
    this.input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        comp.requestSubmit();
      }
    });
    this.sendBtn = h("button", "oc-send");
    this.sendBtn.type = "submit";
    this.sendBtn.append(icon("send"));
    comp.append(this.input, this.sendBtn);
    comp.addEventListener("submit", (e) => {
      e.preventDefault();
      if (this.busy) return this.abort?.abort();
      const q = this.input.value.trim();
      if (q) void this.ask(q);
    });

    p.append(head, this.log, this.sugs, comp, this.live);
    if (c.show_powered_by) {
      const f = h("div", "oc-foot");
      const a = h("a");
      a.href = "https://onechat.app/?ref=widget";
      a.target = "_blank";
      a.rel = "noopener";
      a.dataset.t = "powered_by";
      f.append(a);
      p.append(f);
    }
    this.panel = p;
    this.root.append(p);
    this.relabel();
    if (this.saved.length) {
      this.saved.forEach((m) => this.draw(m));
      this.renderSuggestions();
    }
  }

  private welcome(): void {
    const text = this.cfg?.welcome?.[this.lang] || "";
    if (text) {
      const b = h("div", "oc-msg oc-bot");
      const body = h("div", "oc-body");
      body.append(render(text));
      b.append(body);
      this.log.append(b);
    }
    this.renderSuggestions();
  }

  private renderSuggestions(): void {
    this.sugs.replaceChildren();
    const list = this.saved.length ? [] : this.cfg?.suggestions?.[this.lang] || [];
    this.sugs.hidden = list.length === 0;
    for (const s of list) {
      const b = h("button", undefined, s);
      b.type = "button";
      b.addEventListener("click", () => void this.ask(s));
      this.sugs.append(b);
    }
  }

  private autosize(): void {
    this.input.style.height = "auto";
    this.input.style.height = `${Math.min(this.input.scrollHeight, 120)}px`;
  }

  private onKey(e: KeyboardEvent): void {
    if (!this.panel || this.panel.hidden) return;
    if (e.key === "Escape") {
      e.stopPropagation();
      this.close();
      return;
    }
    // Focus trap only when the panel covers the screen (phones); on desktop the page stays usable.
    if (e.key === "Tab" && window.matchMedia("(max-width:480px)").matches) {
      const items = Array.from(this.panel.querySelectorAll<HTMLElement>("button,textarea,a[href]")).filter(
        (x) => !x.hasAttribute("disabled") && x.offsetParent !== null,
      );
      if (!items.length) return;
      const active = this.shadow.activeElement as HTMLElement | null;
      const first = items[0];
      const last = items[items.length - 1];
      if (e.shiftKey && active === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && active === last) { e.preventDefault(); first.focus(); }
    }
  }

  private scrollDown(): void {
    if (this.log) this.log.scrollTop = this.log.scrollHeight;
  }

  // ------------------------------------------------------------------------------------ persistence
  private storageKey(): string {
    return `oc:chat:${this.opts.key}`;
  }

  private restore(): void {
    try {
      const raw = store("session")?.getItem(this.storageKey());
      if (!raw) return;
      const data = JSON.parse(raw);
      this.conversationId = typeof data.c === "string" ? data.c : null;
      this.saved = Array.isArray(data.m) ? data.m.slice(-MAX_SAVED) : [];
    } catch {
      this.saved = [];
    }
  }

  private persist(): void {
    if (this.opts.mount) return;
    try {
      store("session")?.setItem(this.storageKey(), JSON.stringify({ c: this.conversationId, m: this.saved.slice(-MAX_SAVED) }));
    } catch {
      /* quota or blocked: keep going */
    }
  }

  private visitor(): string {
    const s = store("local");
    let v = s?.getItem("oc:v");
    if (!v) {
      v = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
      s?.setItem("oc:v", v);
    }
    return v;
  }

  // ------------------------------------------------------------------------------------ network
  private async session(force = false): Promise<string> {
    if (!force && this.token && Date.now() < this.tokenExp - 30_000) return this.token;
    const res = await fetch(`${this.opts.api}/v1/widget/session`, {
      method: "POST",
      credentials: "omit",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key: this.opts.key, visitor: this.visitor() }),
    });
    if (!res.ok) throw await readError(res);
    const data = await res.json();
    this.token = data.token;
    this.tokenExp = Date.now() + (Number(data.expires_in) || 900) * 1000;
    return this.token;
  }

  private async ask(question: string): Promise<void> {
    if (this.busy) return;
    if (this.opts.mount) return; // preview never sends
    this.input.value = "";
    this.autosize();
    this.sugs.hidden = true;
    const me: Saved = { role: "me", text: question };
    this.saved.push(me);
    this.draw(me);
    const bot: Saved = { role: "bot", text: "" };
    const bubble = h("div", "oc-msg oc-bot");
    const body = h("div", "oc-body oc-streaming");
    bubble.append(body);
    const status = h("div", "oc-status");
    status.append(h("i"), h("i"), h("i"), h("span", undefined, this.t("searching")));
    this.log.append(status);
    this.scrollDown();
    this.setBusy(true);
    this.abort = new AbortController();
    let frame = 0;
    const paint = () => {
      frame = 0;
      body.replaceChildren(render(bot.text, (n) => this.flash(bubble, n)));
      this.scrollDown();
    };
    const onEvent = (ev: StreamEvent) => {
      if (ev.type === "meta" && typeof ev.conversation_id === "string") this.conversationId = ev.conversation_id;
      else if (ev.type === "delta") {
        if (!bubble.isConnected) { status.remove(); this.log.append(bubble); }
        bot.text += String(ev.text ?? "");
        if (!frame) frame = requestAnimationFrame(paint);
      } else if (ev.type === "sources") bot.sources = (ev.items as Source[]) || [];
      else if (ev.type === "error") bot.text = bot.text || String(ev.message || this.t("error"));
      else if (ev.type === "done") {
        bot.mid = (ev.message_id as string) || null;
        bot.notice = Boolean(ev.notice);
      }
    };
    const run = async (retry: boolean): Promise<void> => {
      const token = await this.session(!retry);
      await stream(`${this.opts.api}/v1/widget/chat`, {
        method: "POST",
        credentials: "omit",
        signal: this.abort!.signal,
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ question, conversation_id: this.conversationId, lang: this.lang }),
      }, onEvent);
    };
    try {
      try {
        await run(true);
      } catch (err) {
        if (err instanceof HttpError && err.status === 401) await run(false); // expired token: one fresh session
        else throw err;
      }
    } catch (err) {
      if ((err as Error)?.name !== "AbortError") {
        bot.notice = true;
        bot.text = err instanceof HttpError && err.status === 429 ? this.t("rate_limited") : this.t("error");
      }
    } finally {
      if (frame) cancelAnimationFrame(frame);
      status.remove();
      bubble.remove();
      if (!bot.text) bot.text = "…";
      this.saved.push(bot);
      this.draw(bot);
      this.live.textContent = plain(bot.text);
      this.setBusy(false);
      this.persist();
    }
  }

  private setBusy(on: boolean): void {
    this.busy = on;
    this.sendBtn.replaceChildren(icon(on ? "stop" : "send"));
    this.sendBtn.setAttribute("aria-label", this.t(on ? "stop" : "send"));
    if (!on) this.abort = undefined;
  }

  private flash(bubble: HTMLElement, n: number): void {
    const chip = bubble.querySelector<HTMLElement>(`[data-src="${n}"]`);
    if (!chip) return;
    chip.classList.add("oc-flash");
    chip.scrollIntoView({ block: "nearest" });
    setTimeout(() => chip.classList.remove("oc-flash"), 1200);
  }

  // ------------------------------------------------------------------------------------ drawing
  private draw(m: Saved): void {
    const bubble = h("div", m.role === "me" ? "oc-msg oc-me" : `oc-msg oc-bot${m.notice ? " oc-notice" : ""}`);
    if (m.role === "me") {
      bubble.textContent = m.text;
      if (BN.test(m.text)) bubble.lang = "bn";
      this.log.append(bubble);
      this.scrollDown();
      return;
    }
    const body = h("div", "oc-body");
    body.append(render(m.text, (n) => this.flash(bubble, n)));
    if (BN.test(m.text)) body.lang = "bn";
    bubble.append(body);
    const cited = (m.sources || []).filter((s) => s.cited !== false);
    if (cited.length) {
      const row = h("div", "oc-srcs");
      row.setAttribute("aria-label", this.t("sources"));
      for (const s of cited.slice(0, 6)) {
        const label = [s.title, s.section].filter(Boolean).join(" · ") || this.t("sources");
        const chip = s.url ? h("a", "oc-src") : h("span", "oc-src");
        if (s.url && chip instanceof HTMLAnchorElement) {
          chip.href = s.url;
          chip.target = "_blank";
          chip.rel = "noopener noreferrer nofollow";
        }
        chip.dataset.src = String(s.id ?? "");
        if (s.id !== undefined) chip.append(h("b", undefined, String(s.id)));
        chip.append(h("span", undefined, label));
        chip.title = label;
        row.append(chip);
      }
      bubble.append(row);
    }
    if (!m.notice && m.text && m.text !== "…") bubble.append(this.actions(m));
    this.log.append(bubble);
    this.scrollDown();
  }

  private actions(m: Saved): HTMLElement {
    const row = h("div", "oc-acts");
    const copy = h("button");
    copy.type = "button";
    copy.setAttribute("aria-label", this.t("copy"));
    copy.append(icon("copy", "oc-i sm"));
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(plain(m.text));
        copy.replaceChildren(icon("check", "oc-i sm"));
        setTimeout(() => copy.replaceChildren(icon("copy", "oc-i sm")), 1500);
      } catch { /* clipboard blocked */ }
    });
    row.append(copy);
    if (m.mid) {
      const note = h("small");
      const vote = (value: 1 | -1, btn: HTMLButtonElement, other: HTMLButtonElement) => async () => {
        const on = btn.getAttribute("aria-pressed") !== "true";
        btn.setAttribute("aria-pressed", String(on));
        other.setAttribute("aria-pressed", "false");
        try {
          const token = await this.session();
          const res = await fetch(`${this.opts.api}/v1/widget/feedback`, {
            method: "POST",
            credentials: "omit",
            headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
            body: JSON.stringify({ conversation_id: this.conversationId, message_id: m.mid, value: on ? value : 0 }),
          });
          note.textContent = res.ok && on ? this.t("thanks") : "";
        } catch {
          note.textContent = "";
        }
      };
      const up = h("button");
      const down = h("button");
      for (const [b, label, rot] of [[up, "helpful", 0], [down, "not_helpful", 180]] as const) {
        b.type = "button";
        b.setAttribute("aria-pressed", "false");
        b.setAttribute("aria-label", this.t(label));
        b.append(icon("up", "oc-i sm", rot));
      }
      up.addEventListener("click", vote(1, up, down));
      down.addEventListener("click", vote(-1, down, up));
      row.append(up, down, note);
    }
    return row;
  }

  /** Console preview content: a short exchange showing every element. */
  private sample(): void {
    const bn = this.lang === "bn";
    this.log.replaceChildren();
    this.welcome();
    this.sugs.hidden = true;
    const q: Saved = { role: "me", text: bn ? "রিফান্ড পেতে কত দিন লাগে?" : "How long do refunds take?" };
    const a: Saved = {
      role: "bot",
      text: bn
        ? "রিফান্ড সাধারণত **৫–৭ কর্মদিবসে** আপনার অ্যাকাউন্টে পৌঁছায় [S1]। কার্ডে পেমেন্ট হলে ব্যাংক আরও ২ দিন নিতে পারে [S2]।"
        : "Refunds usually reach your account in **5–7 business days** [S1]. Card payments can take 2 more days at the bank [S2].",
      sources: [
        { id: 1, title: bn ? "রিফান্ড নীতি" : "Refund policy", section: bn ? "সময়সীমা" : "Timelines", cited: true },
        { id: 2, title: "Billing FAQ", cited: true },
      ],
      mid: "preview",
    };
    this.draw(q);
    this.draw(a);
  }
}

let fontsLoaded = false;
function loadFonts(api: string): void {
  // Fonts load only after the panel first opens; @font-face must live in the document to apply inside shadow roots.
  if (fontsLoaded) return;
  fontsLoaded = true;
  const css = [400, 700]
    .map((w) => `@font-face{font-family:"Instrument Sans";font-style:normal;font-weight:${w};font-display:swap;` +
      `src:url("${api}/widget/fonts/instrument-sans-${w}.woff") format("woff")}`)
    .join("");
  const style = document.createElement("style");
  style.setAttribute("data-onechat-fonts", "");
  style.textContent = css;
  document.head.append(style);
}
