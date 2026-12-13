/** The handful of Lucide-style icons the widget uses (24-unit grid, 1.75 stroke), built as DOM, never as HTML. */
const PATHS: Record<string, string[]> = {
  message: ["M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"],
  x: ["M6 6l12 12M18 6 6 18"],
  send: ["M4 12 20 4l-6 16-3-7z", "m11 13 9-9"],
  up: ["M7 10v11H4V10z", "M7 10l4-7a2.5 2.5 0 0 1 3 3l-1 4h5.5a2 2 0 0 1 2 2.3l-1.2 7A2 2 0 0 1 17.3 21H7"],
  copy: ["M8 8h12v12H8z", "M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"],
  check: ["m5 12.5 4.5 4.5L19 7.5"],
  refresh: ["M20 11a8 8 0 0 0-14.3-4.9L4 8", "M4 3v5h5", "M4 13a8 8 0 0 0 14.3 4.9L20 16", "M20 21v-5h-5"],
  file: ["M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z", "M14 3v5h5"],
  globe: ["M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18", "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z"],
  stop: ["M7 7h10v10H7z"],
};

const NS = "http://www.w3.org/2000/svg";

export function icon(name: keyof typeof PATHS | string, cls = "oc-i", rotate = 0): SVGSVGElement {
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", cls);
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  const g = document.createElementNS(NS, "g");
  if (rotate) g.setAttribute("transform", `rotate(${rotate} 12 12)`);
  for (const d of PATHS[name] || []) {
    const p = document.createElementNS(NS, "path");
    p.setAttribute("d", d);
    g.append(p);
  }
  svg.append(g);
  return svg;
}
