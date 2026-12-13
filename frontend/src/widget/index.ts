/**
 * OneChat widget entry. Paste on a site:
 *   <script src="https://YOUR-ONECHAT/widget/onechat.js" data-key="oc_pk_…" defer></script>
 * Only the launcher is painted until the visitor opens the chat. Public API on window.OneChat:
 *   open() · close() · toggle() · setLanguage("bn" | "en") · newChat() · destroy()
 *   preview(element, config, lang?) → a non-floating, offline copy for the console's branding studio
 */
import { type Lang, type WidgetConfig, Widget } from "./widget";

interface OneChatApi {
  version: string;
  open(): void;
  close(): void;
  toggle(): void;
  setLanguage(lang: Lang): void;
  newChat(): void;
  destroy(): void;
  preview(el: HTMLElement, config: WidgetConfig, lang?: Lang): { update(c: WidgetConfig, l?: Lang): void; destroy(): void };
}

declare global {
  interface Window {
    OneChat?: OneChatApi;
    OneChatSettings?: { key?: string; api?: string; lang?: Lang };
  }
}

(function boot() {
  if (window.OneChat) return; // pasted twice: keep the first
  const script = document.currentScript as HTMLScriptElement | null;
  const settings = window.OneChatSettings || {};
  const key = settings.key || script?.dataset.key || "";
  const api = (settings.api || script?.dataset.api || (script ? new URL(script.src).origin : location.origin)).replace(/\/$/, "");
  const langAttr = (settings.lang || script?.dataset.lang) as Lang | undefined;
  let widget: Widget | null = null;

  const start = () => {
    if (!key) {
      console.warn("OneChat: add data-key=\"oc_pk_…\" to the script tag.");
      return;
    }
    widget = new Widget({ key, api, lang: langAttr });
  };

  window.OneChat = {
    version: "__VERSION__",
    open: () => widget?.open(),
    close: () => widget?.close(),
    toggle: () => widget?.toggle(),
    setLanguage: (l) => widget?.setLanguage(l),
    newChat: () => widget?.newChat(),
    destroy: () => { widget?.destroy(); widget = null; },
    preview(el, config, lang) {
      const w = new Widget({ key: "preview", api, mount: el, config, lang: lang || config.default_language, sample: true });
      return { update: (c, l) => w.update(c, l), destroy: () => w.destroy() };
    },
  };

  if (script?.dataset.preview === "true") return; // console loads the script only for preview()
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start, { once: true });
  else start();
})();
