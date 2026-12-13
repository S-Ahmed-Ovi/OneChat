/**
 * A small markdown subset rendered straight into DOM nodes. No HTML string is ever built and innerHTML is never
 * used, so model output cannot inject markup. Supported: paragraphs (single newlines become line breaks), headings
 * (shown as bold lines), bold, italic, inline code, fenced code blocks, bulleted and numbered lists, simple pipe
 * tables, links and bare URLs (http, https, mailto only; anything else stays text), and [S1] citation markers.
 */

export type CiteHandler = (n: number) => void;

const SAFE_URL = /^(https?:\/\/|mailto:)[^\s<>"']+$/i;

export function safeUrl(raw: string): string | null {
  const url = raw.trim();
  if (!SAFE_URL.test(url)) return null;
  try {
    const u = new URL(url);
    return u.protocol === "http:" || u.protocol === "https:" || u.protocol === "mailto:" ? u.href : null;
  } catch {
    return null;
  }
}

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function link(href: string, text: string): HTMLAnchorElement {
  const a = el("a", "oc-link", text);
  a.href = href;
  a.target = "_blank";
  a.rel = "noopener noreferrer nofollow";
  return a;
}

// ----------------------------------------------------------------------------------------- inline
const INLINE = new RegExp(
  [
    "`([^`\\n]+)`",                                   // 1 code
    "\\*\\*([^*\\n]+?)\\*\\*",                        // 2 bold
    "__([^_\\n]+?)__",                                // 3 bold
    "\\*([^*\\n]+?)\\*",                              // 4 italic
    "(?<![\\w])_([^_\\n]+?)_(?![\\w])",               // 5 italic (not inside snake_case)
    "\\[([^\\]\\n]+)\\]\\(([^)\\s]+)\\)",              // 6 text, 7 url
    "\\[S(\\d{1,2})((?:\\s*[,;]\\s*S?\\d{1,2})*)\\]", // 8 first cite, 9 more cites
    "((?:https?:\\/\\/|mailto:)[^\\s<>()\\[\\]]+[^\\s<>()\\[\\].,;:!?'\"])", // 10 bare url
  ].join("|"),
  "g",
);

export function inline(text: string, onCite?: CiteHandler): DocumentFragment {
  const frag = document.createDocumentFragment();
  let last = 0;
  const re = new RegExp(INLINE.source, "g");   // per call: nested calls (bold inside a link…) must not share lastIndex
  for (let m = re.exec(text); m; m = re.exec(text)) {
    if (m.index > last) frag.append(text.slice(last, m.index));
    last = m.index + m[0].length;
    if (m[1] !== undefined) frag.append(el("code", "oc-code", m[1]));
    else if (m[2] !== undefined || m[3] !== undefined) {
      const b = el("strong");
      b.append(inline(m[2] ?? m[3], onCite));
      frag.append(b);
    } else if (m[4] !== undefined || m[5] !== undefined) {
      const i = el("em");
      i.append(inline(m[4] ?? m[5], onCite));
      frag.append(i);
    } else if (m[6] !== undefined) {
      const href = safeUrl(m[7]);
      frag.append(href ? link(href, m[6]) : m[6]);
    } else if (m[8] !== undefined) {
      const nums = [m[8], ...(m[9] || "").split(/[,;]/).map((s) => s.replace(/\D/g, "")).filter(Boolean)];
      for (const n of nums) frag.append(cite(Number(n), onCite));
    } else if (m[10] !== undefined) {
      const href = safeUrl(m[10]);
      frag.append(href ? link(href, m[10]) : m[10]);
    }
  }
  if (last < text.length) frag.append(text.slice(last));
  return frag;
}

function cite(n: number, onCite?: CiteHandler): HTMLElement {
  const b = el("button", "oc-cite", String(n));
  b.type = "button";
  b.setAttribute("aria-label", `Source ${n}`);
  b.dataset.cite = String(n);
  if (onCite) b.addEventListener("click", () => onCite(n));
  return b;
}

// ----------------------------------------------------------------------------------------- blocks
const BULLET = /^\s*[-*•]\s+(.*)$/;
const NUMBERED = /^\s*(\d{1,3})[.)]\s+(.*)$/;
const HEADING = /^\s*#{1,6}\s+(.*)$/;
const TABLE_SEP = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

function cells(line: string): string[] {
  let s = line.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|")) s = s.slice(0, -1);
  return s.split("|").map((c) => c.trim());
}

export function render(md: string, onCite?: CiteHandler): DocumentFragment {
  const out = document.createDocumentFragment();
  const lines = md.replace(/\r\n?/g, "\n").split("\n");
  let para: string[] = [];
  const flush = () => {
    if (!para.length) return;
    const p = el("p");
    para.forEach((l, i) => {
      if (i) p.append(el("br"));
      p.append(inline(l, onCite));
    });
    out.append(p);
    para = [];
  };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (/^\s*```/.test(line)) {                    // fenced code; an unclosed fence (still streaming) runs to the end
      flush();
      const body: string[] = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) body.push(lines[i++]);
      const pre = el("pre", "oc-pre");
      pre.append(el("code", undefined, body.join("\n")));
      out.append(pre);
      continue;
    }
    if (!line.trim()) { flush(); continue; }
    const h = HEADING.exec(line);
    if (h) { flush(); const p = el("p", "oc-h"); p.append(inline(h[1], onCite)); out.append(p); continue; }
    if (line.includes("|") && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1])) {
      flush();
      const wrap = el("div", "oc-table");
      const table = el("table");
      const head = el("tr");
      for (const c of cells(line)) { const th = el("th"); th.append(inline(c, onCite)); head.append(th); }
      const thead = el("thead"); thead.append(head); table.append(thead);
      const tbody = el("tbody");
      i += 2;
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        const tr = el("tr");
        for (const c of cells(lines[i])) { const td = el("td"); td.append(inline(c, onCite)); tr.append(td); }
        tbody.append(tr);
        i++;
      }
      i--;
      table.append(tbody);
      wrap.append(table);
      out.append(wrap);
      continue;
    }
    const b = BULLET.exec(line);
    const n = b ? null : NUMBERED.exec(line);
    if (b || n) {
      flush();
      const list = b ? el("ul") : el("ol");
      if (n && n[1] !== "1") (list as HTMLOListElement).start = Number(n[1]);
      const re = b ? BULLET : NUMBERED;
      while (i < lines.length) {
        const m = re.exec(lines[i]);
        if (m) {
          const li = el("li");
          li.append(inline(b ? m[1] : m[2], onCite));
          list.append(li);
          i++;
        } else if (lines[i].trim() && /^\s{2,}\S/.test(lines[i]) && list.lastChild) {
          list.lastChild.appendChild(el("br"));          // indented continuation line
          list.lastChild.appendChild(inline(lines[i].trim(), onCite));
          i++;
        } else break;
      }
      i--;
      out.append(list);
      continue;
    }
    para.push(line);
  }
  flush();
  return out;
}
