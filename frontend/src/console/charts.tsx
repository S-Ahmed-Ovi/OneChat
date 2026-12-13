/** d3-scale/shape charts rendered by React (d3 does the maths; React owns the DOM). Colours: --viz-1 (rani) and
 * --viz-2 (blue), validated as a pair; every chart has a legend, a hover tooltip and a table elsewhere on the page. */
import { max } from "d3-array";
import { scaleBand, scaleLinear, scalePoint } from "d3-scale";
import { line } from "d3-shape";
import { useCallback, useRef, useState } from "react";

const H = 220;
const M = { t: 10, r: 12, b: 26, l: 44 };

function useWidth(): [(el: HTMLDivElement | null) => void, number] {
  const [w, setW] = useState(640);
  const ro = useRef<ResizeObserver | null>(null);
  const ref = useCallback((el: HTMLDivElement | null) => {
    ro.current?.disconnect();
    if (!el) return;
    setW(Math.max(280, Math.floor(el.getBoundingClientRect().width)));
    ro.current = new ResizeObserver((e) => setW(Math.max(280, Math.floor(e[0].contentRect.width))));
    ro.current.observe(el);
  }, []);
  return [ref, w];
}

const shortDay = (iso: string) => new Date(iso + "T00:00:00Z").toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

function ticks(n: number, every: number) {
  return (_: any, i: number) => i % every === 0 || i === n - 1;
}

/** Rounded top only (4px data-end), square at the baseline. */
function barPath(x: number, y: number, w: number, h: number, r = 4): string {
  if (h <= 0) return "";
  const rr = Math.min(r, w / 2, h);
  return `M${x},${y + h}V${y + rr}Q${x},${y} ${x + rr},${y}H${x + w - rr}Q${x + w},${y} ${x + w},${y + rr}V${y + h}Z`;
}

export interface Day { day: string; answers: number; answered: number; unanswered: number; errors: number; cache_hits: number; p50_ms: number | null; p95_ms: number | null }

export function VolumeChart({ series }: { series: Day[] }) {
  const [ref, width] = useWidth();
  const [hover, setHover] = useState<number | null>(null);
  const w = width - M.l - M.r;
  const x = scaleBand<number>().domain(series.map((_, i) => i)).range([0, w]).paddingInner(series.length > 40 ? 0.15 : 0.3);
  const top = Math.max(4, max(series, (d) => d.answers) || 0);
  const y = scaleLinear().domain([0, top]).nice(4).range([H - M.t - M.b, 0]);
  const every = Math.ceil(series.length / Math.max(2, Math.floor(w / 70)));
  const d = hover != null ? series[hover] : null;
  return (
    <div ref={ref} style={{ position: "relative" }}>
      <svg className="chart" width={width} height={H} role="img" aria-label="Answers per day, answered and not answered">
        <g transform={`translate(${M.l},${M.t})`}>
          <g className="grid">{y.ticks(4).map((t) => <line key={t} x1={0} x2={w} y1={y(t)} y2={y(t)} />)}</g>
          <g className="axis">
            {y.ticks(4).map((t) => <text key={t} x={-8} y={y(t)} dy="0.32em" textAnchor="end">{t}</text>)}
            {series.map((s, i) => ticks(series.length, every)(s, i) && (
              <text key={s.day} x={(x(i) || 0) + x.bandwidth() / 2} y={H - M.t - M.b + 18} textAnchor="middle">{shortDay(s.day)}</text>
            ))}
            <line x1={0} x2={w} y1={y(0)} y2={y(0)} />
          </g>
          {series.map((s, i) => {
            const bx = x(i) || 0, bw = x.bandwidth();
            const other = s.answers - s.answered;
            const hA = y(0) - y(s.answered);
            const hO = y(0) - y(other);
            const gap = s.answered && other ? 2 : 0;    // 2px surface gap between stacked fills
            return (
              <g key={s.day} opacity={hover == null || hover === i ? 1 : 0.45}>
                <path d={barPath(bx, y(s.answered), bw, hA, other ? 0 : 4)} fill="var(--viz-1)" />
                <path d={barPath(bx, y(s.answered) - hO - gap, bw, Math.max(0, hO), 4)} fill="var(--viz-2)" />
                <rect x={bx - x.step() * x.paddingInner() / 2} width={x.step()} y={0} height={y(0)} fill="transparent"
                  onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} />
              </g>
            );
          })}
        </g>
      </svg>
      {d && (
        <div className="tip" style={{ left: Math.min(width - 170, M.l + (x(hover!) || 0)), top: 4 }}>
          <b>{shortDay(d.day)}</b><br />{d.answers} questions · {d.answered} answered<br />
          {d.answers - d.answered} not answered{d.errors ? ` (${d.errors} errors or limits)` : ""}<br />{d.cache_hits} from cache
        </div>
      )}
    </div>
  );
}

export function LatencyChart({ series }: { series: Day[] }) {
  const [ref, width] = useWidth();
  const [hover, setHover] = useState<number | null>(null);
  const w = width - M.l - M.r;
  const x = scalePoint<number>().domain(series.map((_, i) => i)).range([0, w]);
  const top = Math.max(500, max(series, (d) => d.p95_ms || 0) || 0);
  const y = scaleLinear().domain([0, top]).nice(4).range([H - M.t - M.b, 0]);
  const mk = (k: "p50_ms" | "p95_ms") =>
    line<Day>().defined((d) => d[k] != null).x((_, i) => x(i) || 0).y((d) => y(d[k] || 0))(series) || "";
  const every = Math.ceil(series.length / Math.max(2, Math.floor(w / 70)));
  const d = hover != null ? series[hover] : null;
  const fmt = (v: number) => (v >= 1000 ? `${(v / 1000).toFixed(1)}s` : `${v}`);
  return (
    <div ref={ref} style={{ position: "relative" }}
      onMouseMove={(e) => {
        const r = (e.currentTarget as HTMLDivElement).getBoundingClientRect();
        const px = e.clientX - r.left - M.l;
        const i = Math.round(px / (x.step() || 1));
        setHover(i >= 0 && i < series.length ? i : null);
      }} onMouseLeave={() => setHover(null)}>
      <svg className="chart" width={width} height={H} role="img" aria-label="Answer time per day, median and 95th percentile">
        <g transform={`translate(${M.l},${M.t})`}>
          <g className="grid">{y.ticks(4).map((t) => <line key={t} x1={0} x2={w} y1={y(t)} y2={y(t)} />)}</g>
          <g className="axis">
            {y.ticks(4).map((t) => <text key={t} x={-8} y={y(t)} dy="0.32em" textAnchor="end">{fmt(t)}</text>)}
            {series.map((s, i) => ticks(series.length, every)(s, i) && (
              <text key={s.day} x={x(i)} y={H - M.t - M.b + 18} textAnchor="middle">{shortDay(s.day)}</text>
            ))}
            <line x1={0} x2={w} y1={y(0)} y2={y(0)} />
          </g>
          {hover != null && <line x1={x(hover)} x2={x(hover)} y1={0} y2={y(0)} stroke="var(--line-strong)" />}
          <path d={mk("p95_ms")} fill="none" stroke="var(--viz-2)" strokeWidth={2} strokeLinejoin="round" />
          <path d={mk("p50_ms")} fill="none" stroke="var(--viz-1)" strokeWidth={2} strokeLinejoin="round" />
          {d && (["p95_ms", "p50_ms"] as const).map((k) => d[k] != null && (
            <circle key={k} cx={x(hover!)} cy={y(d[k] || 0)} r={4.5} fill={k === "p50_ms" ? "var(--viz-1)" : "var(--viz-2)"} stroke="var(--surface)" strokeWidth={2} />
          ))}
        </g>
      </svg>
      {d && (
        <div className="tip" style={{ left: Math.min(width - 150, M.l + (x(hover!) || 0) + 10), top: 4 }}>
          <b>{shortDay(d.day)}</b><br />median {d.p50_ms == null ? "—" : `${d.p50_ms} ms`}<br />95th pct {d.p95_ms == null ? "—" : `${d.p95_ms} ms`}
        </div>
      )}
    </div>
  );
}

export function Sparkline({ values, label }: { values: number[]; label: string }) {
  const w = 160, h = 30;
  if (!values.some((v) => v > 0)) return <svg viewBox={`0 0 ${w} ${h}`} aria-hidden="true" />;
  const x = scaleLinear().domain([0, Math.max(1, values.length - 1)]).range([1, w - 1]);
  const y = scaleLinear().domain([0, Math.max(...values)]).range([h - 2, 2]);
  const d = line<number>().x((_, i) => x(i)).y((v) => y(v))(values) || "";
  return (
    <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" role="img" aria-label={label}>
      <path d={d} fill="none" stroke="var(--viz-1)" strokeWidth={2} vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
    </svg>
  );
}

/** Playground timing waterfall: stages laid out in the order they run. */
export function Waterfall({ timing, cacheLayer }: { timing: Record<string, number>; cacheLayer?: string | null }) {
  const total = Math.max(1, timing.total || 0);
  const a = timing.analyze || 0;
  const rows: { k: string; label: string; start: number; ms: number; cls?: string }[] = [];
  rows.push({ k: "analyze", label: "Analyse", start: 0, ms: a });
  let t = a;
  for (const [k, label] of [["embed", "Embed"], ["search", "Search"], ["rerank", "Rerank"], ["assemble", "Assemble"]] as const) {
    if (timing[k] != null) { rows.push({ k, label, start: t, ms: timing[k] }); t += timing[k]; }
  }
  if (timing.retrieval_total != null) t = a + timing.retrieval_total;
  if (timing.llm_total != null) {
    rows.push({ k: "llm", label: "Model", start: t, ms: timing.llm_total, cls: "llm" });
    if (timing.llm_first != null && timing.llm_first >= 0) rows.push({ k: "first", label: "First text", start: t + timing.llm_first, ms: timing.llm_first, cls: "first" });
  }
  if (cacheLayer) rows.push({ k: "cache", label: `Cache ${cacheLayer}`, start: 0, ms: total, cls: "cache" });
  rows.push({ k: "total", label: "Total", start: 0, ms: total, cls: "total" });
  const pct = (v: number) => `${Math.min(100, (v / total) * 100)}%`;
  return (
    <div className="wf" role="table" aria-label="Timing">
      {rows.map((r) => (
        <div key={r.k} className={`wf-row ${r.cls || ""}`} role="row">
          <span role="rowheader">{r.label}</span>
          <div className="wf-bar" role="cell"><i style={r.cls === "first" ? { left: pct(r.start), width: 0 } : { left: pct(r.start), width: pct(r.ms) }} /></div>
          <span className="num faint" role="cell">{r.ms} ms</span>
        </div>
      ))}
    </div>
  );
}
