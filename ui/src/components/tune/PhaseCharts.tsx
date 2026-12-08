// Phase correction's chart pieces, in SVG in the Shake&Tune and bed soak charts' style: a line chart with log axes,
// change bars with intervals, the calibration heat map with its before/after wipe, the colour ramps, and the caption
// every chart carries. Before and off are dashed, after and on solid, so they differ without colour.
import { useMemo, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react'
import { useTheme, type Theme } from '../../lib/theme'
import { useWidth } from './common'
import { fmtValue, niceStep } from './ShakeTuneCharts'
import { useTween } from './phase-anim'
import type { CalHeatmap, ChangeBar } from './phase-math'
import { t, type MessageKey } from '../../i18n'

export const BEFORE = 'var(--series-2)'
export const AFTER = 'var(--series-1)'
export const HARMONIC_COLORS = ['var(--series-1)', 'var(--series-2)', 'var(--series-3)', 'var(--series-4)', 'var(--series-5)', 'var(--series-7)', 'var(--series-8)', 'var(--series-9)']
export const harmonicColor = (harmonics: number[], h: number) => HARMONIC_COLORS[Math.max(0, harmonics.indexOf(h)) % HARMONIC_COLORS.length]
export const DASH = '6 4'
export const DOT = '1.5 3.5'

/** A plain-language line under a chart saying what better looks like. */
export function Caption({ children }: { children: ReactNode }) {
  return <p className="m-0 mt-1.5 text-[12px] leading-snug text-ink-3">{children}</p>
}

/** A chart's title and its legend, keyed by line style as well as colour. */
export function ChartHead({ title, legend = [], aside }: { title: ReactNode; legend?: { name: string; color: string; dash?: string; swatch?: 'line' | 'box' }[]; aside?: ReactNode }) {
  return (
    <div className="mb-1.5 flex flex-wrap items-baseline gap-x-3 gap-y-1">
      <span className="text-[13px] font-semibold">{title}</span>
      {legend.length > 0 && (
        <span className="inline-flex flex-wrap gap-x-3 gap-y-0.5 text-[12px] text-ink-2">
          {legend.map((s) => (
            <span key={s.name} className="inline-flex items-center gap-1.5 whitespace-nowrap">
              {s.swatch === 'box' ? (
                <i className="inline-block h-2.5 w-2.5 rounded-[3px]" style={{ background: s.color }} />
              ) : (
                <svg width="18" height="6" aria-hidden>
                  <line x1="1" x2="17" y1="3" y2="3" stroke={s.color} strokeWidth="2" strokeDasharray={s.dash} strokeLinecap="round" />
                </svg>
              )}
              {s.name}
            </span>
          ))}
        </span>
      )}
      <span className="flex-1" />
      {aside}
    </div>
  )
}

const WHYS = ['weak probe response', 'below noise', 'inconsistent probes', 'correction too large', 'no improvement']

/** Why a point kept no correction, in the operator's language when it's one the analysis names. */
export function whyText(why: string) {
  const twice = why.endsWith(' twice')
  const base = twice ? why.slice(0, -6) : why
  if (!WHYS.includes(base)) return why
  const text = t(`tune.phase.why.${base.replace(/ /g, '_')}` as MessageKey)
  return twice ? t('tune.phase.why_twice', { why: text }) : text
}

/** A panel of the report, as a card inside the card. */
export function Panel({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <div className={`min-w-0 rounded-xl p-3 sm:p-3.5 ${className}`} style={{ boxShadow: 'inset 0 0 0 1px var(--line)' }}>{children}</div>
}

// ---------------------------------------------------------------- scales

/** Log-axis ticks at 1, 2 and 5 per decade (or 1 only when they'd crowd). */
export function logTicks(lo: number, hi: number, px: number): number[] {
  if (!(lo > 0) || !(hi > lo)) return []
  const decades = Math.log10(hi / lo)
  const steps = px / Math.max(decades, 0.3) > 150 ? [1, 2, 5] : px / Math.max(decades, 0.3) > 60 ? [1, 3] : [1]
  const out: number[] = []
  for (let e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++)
    for (const m of steps) {
      const v = m * 10 ** e
      if (v >= lo * 0.999 && v <= hi * 1.001) out.push(Number(v.toPrecision(3)))
    }
  return out
}

function linTicks(lo: number, hi: number, px: number): number[] {
  const step = niceStep((hi - lo) / Math.max(2, Math.floor(px / 50)))
  const out: number[] = []
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-6; v += step) out.push(Math.abs(v) < step * 1e-9 ? 0 : Number(v.toPrecision(6)))
  return out
}

const mix = (a: number[], b: number[], k: number) => a.map((x, i) => Math.round(x + (b[i] - x) * k))
const hex = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16))
function ramp(stops: string[], f: number) {
  const s = stops.map(hex)
  const v = Math.min(1, Math.max(0, Number.isFinite(f) ? f : 0)) * (s.length - 1)
  const i = Math.min(s.length - 2, Math.floor(v))
  const [r, g, b] = mix(s[i], s[i + 1], v - i)
  return `rgb(${r} ${g} ${b})`
}

// Sequential: one blue hue, light to dark on a light surface and dark to light on a dark one.
const SEQ = { light: ['#eef3fa', '#a9c8ee', '#5b98e0', '#2a78d6', '#123f7d'], dark: ['#1c2533', '#1f4778', '#2f6fc0', '#5a9eef', '#c4e0ff'] }
// Diverging: blue for quieter, red for louder, a neutral grey between.
const DIV = { light: ['#1d5fae', '#2a78d6', '#a7c6ec', '#e4e6ea', '#f0b0ac', '#e34948', '#a8282b'], dark: ['#7fb0f0', '#3987e5', '#2c5687', '#4a5361', '#86383b', '#e66767', '#ffb0aa'] }

export const seqColor = (theme: Theme, f: number) => ramp(SEQ[theme], f)
/** A change in dB coloured on ±range, quieter blue. */
export const divColor = (theme: Theme, dB: number, range = 10) => ramp(DIV[theme], 0.5 + Math.max(-1, Math.min(1, dB / range)) / 2)
export const seqStops = (theme: Theme) => SEQ[theme]
export const divStops = (theme: Theme) => DIV[theme]

/** A colour scale's legend bar with its end labels. */
export function ScaleBar({ stops, lo, hi, mid, unit }: { stops: string[]; lo: string; hi: string; mid?: string; unit?: string }) {
  return (
    <div className="flex items-center gap-2 text-[11px] text-ink-3">
      <span className="num">{lo}</span>
      <span className="h-2 w-24 rounded-full" style={{ background: `linear-gradient(90deg, ${stops.join(', ')})` }} />
      <span className="num">{hi}</span>
      {mid && <span className="ml-1">{mid}</span>}
      {unit && <span>{unit}</span>}
    </div>
  )
}

// ---------------------------------------------------------------- line chart

export type XYSeries = {
  name: string
  color: string
  y: number[]
  /** Its own x values, else the chart's. */
  x?: number[]
  dash?: string
  width?: number
  markers?: boolean
  /** Left out of the hover readout. */
  quiet?: boolean
}

const L = 46
const R = 12
const T = 22
const B = 34

/**
 * Lines over x, either axis linear or log, with an optional shaded gap between two series, vertical marks, a crosshair
 * that snaps to the nearest x, and a readout of every series there.
 */
export function XYChart({
  x,
  series,
  xLog = false,
  yLog = false,
  yMin,
  yMax,
  gap,
  vlines = [],
  zeroLine = false,
  xFmt = (v) => fmtValue(v),
  yFmt = (v) => fmtValue(v),
  vFmt,
  xTitle,
  yTitle,
  height = 230,
  draw = 1,
  label,
}: {
  x: number[]
  series: XYSeries[]
  xLog?: boolean
  yLog?: boolean
  yMin?: number
  yMax?: number
  gap?: { upper: number; lower: number; color: string }
  vlines?: { x: number; label?: string; color?: string }[]
  zeroLine?: boolean
  xFmt?: (v: number) => string
  yFmt?: (v: number) => string
  /** The readout's values, else as the ticks. */
  vFmt?: (v: number) => string
  xTitle?: string
  yTitle?: string
  height?: number
  /** How much of each line is drawn, 0 to 1, for a line that draws itself in. */
  draw?: number
  label: string
}) {
  const [wrap, width] = useWidth<HTMLDivElement>()
  const [hover, setHover] = useState<number | null>(null)
  const plotW = Math.max(80, width - L - R)
  const plotH = height - T - B
  const xs = (s: XYSeries) => s.x ?? x
  const allX = series.flatMap((s) => xs(s)).filter((v) => Number.isFinite(v) && (!xLog || v > 0))
  const xLo = allX.length ? Math.min(...allX) : 1
  const xHi = allX.length ? Math.max(...allX) : 2
  const ys = series.flatMap((s) => s.y).filter((v) => Number.isFinite(v) && (!yLog || v > 0))
  let lo = yMin ?? (ys.length ? Math.min(...ys) : 0)
  let hi = yMax ?? (ys.length ? Math.max(...ys) : 1)
  if (!yLog) {
    if (yMin == null) lo = Math.min(0, lo)
    if (yMax == null) {
      const step = niceStep((hi - lo) / 4 || 1)
      hi = Math.ceil((hi * 1.04) / step) * step
    }
    if (yMin == null && lo < 0) {
      const step = niceStep((hi - lo) / 4 || 1)
      lo = Math.floor(lo / step) * step
    }
  } else {
    lo = yMin ?? 10 ** Math.floor(Math.log10(lo || 1e-3))
    hi = yMax ?? 10 ** Math.ceil(Math.log10(hi || 1))
  }
  if (!(hi > lo)) hi = lo + 1
  const fx = (v: number) => (xLog ? Math.log(v / xLo) / Math.log(xHi / xLo || 2) : (v - xLo) / (xHi - xLo || 1))
  const fy = (v: number) => (yLog ? Math.log(v / lo) / Math.log(hi / lo) : (v - lo) / (hi - lo))
  const sx = (v: number) => L + fx(v) * plotW
  const sy = (v: number) => T + plotH - Math.min(1.02, Math.max(-0.02, fy(v))) * plotH
  const xTicks = xLog ? logTicks(xLo, xHi, plotW) : linTicks(xLo, xHi, plotW)
  const yTicks = yLog ? logTicks(lo, hi, plotH).filter((_, i, a) => a.length < 6 || i % 2 === 0) : linTicks(lo, hi, plotH)
  const ok = (v: number) => Number.isFinite(v) && (!yLog || v > 0)

  const path = (s: XYSeries) => {
    const sxv = xs(s)
    let d = ''
    let pen = false
    const n = Math.min(sxv.length, s.y.length)
    const last = Math.max(1, Math.round(n * draw))
    for (let i = 0; i < Math.min(n, last); i++) {
      if (!ok(s.y[i]) || !Number.isFinite(sxv[i])) {
        pen = false
        continue
      }
      d += `${pen ? 'L' : 'M'}${sx(sxv[i]).toFixed(1)},${sy(s.y[i]).toFixed(1)}`
      pen = true
    }
    return d
  }
  const gapPath = useMemo(() => {
    if (!gap) return ''
    const a = series[gap.upper]
    const b = series[gap.lower]
    if (!a || !b) return ''
    const idx = x.map((_, i) => i).filter((i) => ok(a.y[i]) && ok(b.y[i]))
    if (idx.length < 2) return ''
    const top = idx.map((i) => `${sx(x[i]).toFixed(1)},${sy(a.y[i]).toFixed(1)}`)
    const bot = idx
      .slice()
      .reverse()
      .map((i) => `${sx(x[i]).toFixed(1)},${sy(b.y[i]).toFixed(1)}`)
    return `M${top.join('L')}L${bot.join('L')}Z`
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gap, series, x, width, height, lo, hi])

  const hoverX = hover != null && x.length ? x.reduce((best, v) => (Math.abs(sx(v) - hover) < Math.abs(sx(best) - hover) ? v : best), x[0]) : null
  const readout = hoverX != null ? series.filter((s) => !s.quiet).map((s) => ({ s, v: s.y[xs(s).indexOf(hoverX)] })) : []

  return (
    <div ref={wrap} className="relative" style={{ height }}>
      <svg
        width={width}
        height={height}
        className="block touch-pan-y"
        role="img"
        aria-label={label}
        onPointerMove={(e) => {
          const r = (e.currentTarget as SVGElement).getBoundingClientRect()
          const px = e.clientX - r.left
          setHover(px >= L - 4 && px <= L + plotW + 4 ? px : null)
        }}
        onPointerLeave={() => setHover(null)}
      >
        {yTicks.map((v) => (
          <g key={`y${v}`}>
            <line x1={L} x2={L + plotW} y1={sy(v)} y2={sy(v)} stroke="var(--line)" />
            <text x={L - 6} y={sy(v) + 4} textAnchor="end" fontSize={11} fill="var(--ink-3)" className="num">
              {yFmt(v)}
            </text>
          </g>
        ))}
        {zeroLine && lo < 0 && hi > 0 && <line x1={L} x2={L + plotW} y1={sy(0)} y2={sy(0)} stroke="var(--line-strong)" />}
        <line x1={L} x2={L + plotW} y1={T + plotH} y2={T + plotH} stroke="var(--line-strong)" />
        {xTicks.map((v) => (
          <text key={`x${v}`} x={sx(v)} y={T + plotH + 15} textAnchor="middle" fontSize={11} fill="var(--ink-3)" className="num">
            {xFmt(v)}
          </text>
        ))}
        {xTitle && (
          <text x={L + plotW} y={height - 3} textAnchor="end" fontSize={11} fill="var(--ink-3)">
            {xTitle}
          </text>
        )}
        {yTitle && (
          <text x={4} y={11} fontSize={11} fill="var(--ink-3)">
            {yTitle}
          </text>
        )}
        {gapPath && <path d={gapPath} fill={gap!.color} fillOpacity={0.14} />}
        {vlines.map((l, i) =>
          l.x >= xLo && l.x <= xHi ? (
            <g key={`v${i}`}>
              <line x1={sx(l.x)} x2={sx(l.x)} y1={T} y2={T + plotH} stroke={l.color ?? 'var(--ink-3)'} strokeOpacity={0.7} />
              {l.label && (
                <text x={sx(l.x)} y={T - 6} textAnchor="middle" fontSize={10.5} fontWeight={600} fill="var(--ink-2)">
                  {l.label}
                </text>
              )}
            </g>
          ) : null,
        )}
        {series.map((s) => (
          <path key={s.name} d={path(s)} fill="none" stroke={s.color} strokeWidth={s.width ?? 2} strokeDasharray={s.dash} strokeLinejoin="round" strokeLinecap="round" />
        ))}
        {series.map((s) =>
          s.markers
            ? xs(s).map((xv, i) =>
                ok(s.y[i]) && i < Math.round(xs(s).length * draw) ? <circle key={`${s.name}${i}`} cx={sx(xv)} cy={sy(s.y[i])} r={3.5} fill={s.dash ? 'var(--surface)' : s.color} stroke={s.dash ? s.color : 'var(--surface)'} strokeWidth={2} /> : null,
              )
            : null,
        )}
        {hoverX != null && <line x1={sx(hoverX)} x2={sx(hoverX)} y1={T} y2={T + plotH} stroke="var(--ink-2)" strokeOpacity={0.5} />}
      </svg>
      {hoverX != null && readout.length > 0 && (
        <div
          className="pointer-events-none absolute z-10 rounded-lg bg-surface px-2.5 py-1.5 text-[12px] leading-snug whitespace-nowrap"
          style={{ left: sx(hoverX) > width / 2 ? undefined : sx(hoverX) + 12, right: sx(hoverX) > width / 2 ? width - sx(hoverX) + 12 : undefined, top: T, boxShadow: 'var(--shadow-overlay)' }}
        >
          <div className="mb-0.5 text-ink-3">{xFmt(hoverX)}</div>
          {readout.map(({ s, v }) => (
            <div key={s.name} className="flex items-center gap-1.5">
              <svg width="14" height="6" aria-hidden>
                <line x1="1" x2="13" y1="3" y2="3" stroke={s.color} strokeWidth="2" strokeDasharray={s.dash} />
              </svg>
              <b className="num">{v != null && Number.isFinite(v) ? (vFmt ?? yFmt)(v) : '—'}</b>
              <span className="text-ink-3">{s.name}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- change bars

/**
 * Change per speed in percent, two bars a speed (motor harmonics and all vibration), each with its 95 % interval. A
 * bar whose interval crosses zero is faded. Bars grow from the zero line.
 */
export function ChangeBars({ groups, speedFmt, height = 230, label }: { groups: { name: string; color: string; bars: ChangeBar[] }[]; speedFmt: (v: number) => string; height?: number; label: string }) {
  const [wrap, width] = useWidth<HTMLDivElement>()
  const [hover, setHover] = useState<{ g: number; i: number } | null>(null)
  const speeds = groups[0]?.bars.map((b) => b.speed) ?? []
  const plotW = Math.max(80, width - L - R)
  const plotH = height - T - B
  let lo = -100
  let hi = 10
  for (const g of groups)
    for (const b of g.bars) {
      for (const v of [b.change, b.ci?.[0], b.ci?.[1]]) if (v != null && Number.isFinite(v)) (lo = Math.min(lo, v)), (hi = Math.max(hi, v))
    }
  const step = niceStep((hi - lo) / 5)
  hi = Math.ceil(hi / step) * step
  lo = Math.floor(lo / step) * step
  const sy = (v: number) => T + ((hi - v) / (hi - lo)) * plotH
  const slot = plotW / Math.max(1, speeds.length)
  const bw = Math.min(20, (slot - 10) / groups.length - 2)
  const bx = (i: number, g: number) => L + slot * i + slot / 2 - (groups.length * (bw + 2)) / 2 + g * (bw + 2) + 1
  const ticks = linTicks(lo, hi, plotH)
  const barPath = (x: number, v: number) => {
    const y0 = sy(0)
    const y1 = sy(v)
    const r = Math.min(4, Math.abs(y1 - y0), bw / 2)
    if (v < 0) return `M${x},${y0}V${y1 - r}Q${x},${y1} ${x + r},${y1}H${x + bw - r}Q${x + bw},${y1} ${x + bw},${y1 - r}V${y0}Z`
    return `M${x},${y0}V${y1 + r}Q${x},${y1} ${x + r},${y1}H${x + bw - r}Q${x + bw},${y1} ${x + bw},${y1 + r}V${y0}Z`
  }
  const h = hover ? groups[hover.g]?.bars[hover.i] : null
  return (
    <div ref={wrap} className="relative" style={{ height }}>
      <svg width={width} height={height} className="block" role="img" aria-label={label} onPointerLeave={() => setHover(null)}>
        {ticks.map((v) => (
          <g key={v}>
            <line x1={L} x2={L + plotW} y1={sy(v)} y2={sy(v)} stroke={v === 0 ? 'var(--line-strong)' : 'var(--line)'} />
            <text x={L - 6} y={sy(v) + 4} textAnchor="end" fontSize={11} fill="var(--ink-3)" className="num">
              {fmtValue(v)}
            </text>
          </g>
        ))}
        {speeds.map((s, i) => (slot < 34 && i % 2 ? null : (
          <text key={s} x={L + slot * i + slot / 2} y={T + plotH + 15} textAnchor="middle" fontSize={11} fill="var(--ink-3)" className="num">
            {speedFmt(s)}
          </text>
        )))}
        <text x={L + plotW} y={height - 3} textAnchor="end" fontSize={11} fill="var(--ink-3)">
          {t('tune.phase.axis_motor_speed')}
        </text>
        <text x={4} y={11} fontSize={11} fill="var(--ink-3)">
          %
        </text>
        {groups.map((g, gi) =>
          g.bars.map((b, i) =>
            b.change == null ? null : (
              <g key={`${gi}-${i}`} opacity={b.faded ? 0.32 : 1} onPointerEnter={() => setHover({ g: gi, i })} tabIndex={0} onFocus={() => setHover({ g: gi, i })} onBlur={() => setHover(null)} className="outline-none">
                <rect x={bx(i, gi) - 3} y={T} width={bw + 6} height={plotH} fill="transparent" />
                <path d={barPath(bx(i, gi), b.change)} fill={g.color} stroke={hover?.g === gi && hover.i === i ? 'var(--ink)' : 'none'} strokeWidth={1} />
                {b.ci && (
                  <g stroke="var(--ink-2)" strokeWidth={1.2}>
                    <line x1={bx(i, gi) + bw / 2} x2={bx(i, gi) + bw / 2} y1={sy(b.ci[0])} y2={sy(b.ci[1])} />
                    <line x1={bx(i, gi) + bw / 2 - 3} x2={bx(i, gi) + bw / 2 + 3} y1={sy(b.ci[0])} y2={sy(b.ci[0])} />
                    <line x1={bx(i, gi) + bw / 2 - 3} x2={bx(i, gi) + bw / 2 + 3} y1={sy(b.ci[1])} y2={sy(b.ci[1])} />
                  </g>
                )}
              </g>
            ),
          ),
        )}
      </svg>
      {h && hover && h.change != null && (
        <div
          className="pointer-events-none absolute z-10 rounded-lg bg-surface px-2.5 py-1.5 text-[12px] leading-snug whitespace-nowrap"
          style={{ left: bx(hover.i, hover.g) > width / 2 ? undefined : Math.max(0, bx(hover.i, hover.g) - 20), right: bx(hover.i, hover.g) > width / 2 ? Math.max(0, width - bx(hover.i, hover.g) - bw - 20) : undefined, top: 0, boxShadow: 'var(--shadow-overlay)' }}
        >
          <div className="text-ink-3">
            {groups[hover.g].name} · {speedFmt(h.speed)} {t('tune.phase.unit_mms')}
          </div>
          <b className="num">{fmtPct(h.change / 100)}</b>
          {h.ci && <span className="ml-1.5 text-ink-3">{t('tune.phase.ci_range', { lo: fmtPct(h.ci[0] / 100), hi: fmtPct(h.ci[1] / 100) })}</span>}
          {h.faded && <div className="text-ink-3">{t('tune.phase.ci_unsure')}</div>}
        </div>
      )}
    </div>
  )
}

/** A change as a signed percent: −87 %, +3 %. */
export function fmtPct(change: number, digits = 0) {
  if (!Number.isFinite(change)) return '—'
  const v = change * 100
  const r = Number(v.toFixed(digits))
  return `${r < 0 ? '−' : r > 0 ? '+' : ''}${Math.abs(r).toFixed(digits)} %`
}

/** A displacement in µm with sensible digits. */
export function fmtUm(v: number) {
  if (!Number.isFinite(v)) return '—'
  const a = Math.abs(v)
  return (a >= 10 ? v.toFixed(1) : a >= 1 ? v.toFixed(2) : a >= 0.01 ? v.toFixed(3) : v.toPrecision(2)).replace('-', '−')
}

/** A speed in mm/s: whole above 20, one decimal below. */
export const fmtSpeed = (v: number) => (v >= 20 ? String(Math.round(v)) : String(Number(v.toFixed(1))))

// ---------------------------------------------------------------- calibration heat map with its wipe

const HL = 50

/**
 * Before and after of every harmonic, direction and speed as one heat map, the after map wiped over the before one.
 * Drag the handle, or focus it and use the arrow keys. A dot marks a point that kept no correction.
 */
export function HeatmapWipe({ map, height = 248 }: { map: CalHeatmap; height?: number }) {
  const [theme] = useTheme()
  const [wrap, width] = useWidth<HTMLDivElement>()
  const [wipe, setWipe] = useState<number | null>(null)
  const [intro] = useTween(1300, map, 350)
  const [hover, setHover] = useState<{ r: number; c: number } | null>(null)
  const dragging = useRef(false)
  const plotW = Math.max(80, width - HL - 8)
  const plotH = height - 22 - 30
  const top = 22
  const cw = plotW / Math.max(1, map.speeds.length)
  const ch = plotH / Math.max(1, map.rows.length)
  // The wipe sweeps in from the right to the middle once, then stays where the operator leaves it.
  const pos = wipe ?? 1 - 0.5 * intro
  const wx = HL + pos * plotW
  const lo = map.max / 300
  const f = (v: number) => (v > lo ? Math.log(v / lo) / Math.log(map.max / lo) : 0)
  const move = (e: PointerEvent<SVGElement>) => {
    const r = (e.currentTarget as SVGElement).getBoundingClientRect()
    setWipe(Math.min(1, Math.max(0, (e.clientX - r.left - HL) / plotW)))
  }
  const key = (e: KeyboardEvent) => {
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault()
      setWipe(Math.min(1, Math.max(0, pos + (e.key === 'ArrowLeft' ? -0.05 : 0.05))))
    }
  }
  const cells = (layer: 'before' | 'after') =>
    map.cells.flatMap((row, r) =>
      row.map((c, i) =>
        c ? <rect key={`${layer}${r}-${i}`} x={HL + i * cw + 1} y={top + r * ch + 1} width={cw - 2} height={ch - 2} rx={3} fill={seqColor(theme, f(c[layer]))} /> : <rect key={`${layer}${r}-${i}`} x={HL + i * cw + 1} y={top + r * ch + 1} width={cw - 2} height={ch - 2} rx={3} fill="var(--inset)" />,
      ),
    )
  const id = useMemo(() => `wipe${Math.random().toString(36).slice(2, 8)}`, [])
  const hc = hover ? map.cells[hover.r]?.[hover.c] : null
  return (
    <div ref={wrap} className="relative" style={{ height }}>
      <svg
        width={width}
        height={height}
        className="block touch-pan-y select-none"
        role="img"
        aria-label={t('tune.phase.heatmap_title')}
        onPointerDown={(e) => {
          dragging.current = true
          ;(e.target as Element).setPointerCapture?.(e.pointerId)
          move(e)
        }}
        onPointerMove={(e) => {
          if (dragging.current) return move(e)
          const r = (e.currentTarget as SVGElement).getBoundingClientRect()
          const c = Math.floor((e.clientX - r.left - HL) / cw)
          const rr = Math.floor((e.clientY - r.top - top) / ch)
          setHover(c >= 0 && c < map.speeds.length && rr >= 0 && rr < map.rows.length ? { r: rr, c } : null)
        }}
        onPointerUp={() => (dragging.current = false)}
        onPointerLeave={() => setHover(null)}
      >
        <defs>
          <clipPath id={id}>
            <rect x={wx} y={0} width={Math.max(0, width - wx)} height={height} />
          </clipPath>
        </defs>
        <text x={HL} y={13} fontSize={11.5} fontWeight={700} fill="var(--ink-2)">
          {t('tune.phase.before')}
        </text>
        <text x={HL + plotW} y={13} textAnchor="end" fontSize={11.5} fontWeight={700} fill="var(--ink-2)">
          {t('tune.phase.after')}
        </text>
        {map.rows.map((r, i) => (
          <text key={i} x={HL - 8} y={top + i * ch + ch / 2 + 4} textAnchor="end" fontSize={11} fill="var(--ink-3)" className="num">
            H{r.h} {r.dir > 0 ? '+' : '−'}
          </text>
        ))}
        {map.speeds.map((s, i) =>
          cw > 26 || i % 2 === 0 ? (
            <text key={s} x={HL + i * cw + cw / 2} y={top + plotH + 15} textAnchor="middle" fontSize={11} fill="var(--ink-3)" className="num">
              {fmtSpeed(s)}
            </text>
          ) : null,
        )}
        <text x={HL + plotW} y={height - 2} textAnchor="end" fontSize={11} fill="var(--ink-3)">
          {t('tune.phase.axis_motor_speed')}
        </text>
        <g>{cells('before')}</g>
        <g clipPath={`url(#${id})`}>{cells('after')}</g>
        {map.cells.flatMap((row, r) =>
          row.map((c, i) => (c && !c.ok ? <circle key={`d${r}-${i}`} cx={HL + i * cw + cw / 2} cy={top + r * ch + ch / 2} r={2} fill="var(--ink-2)" /> : null)),
        )}
        {hover && <rect x={HL + hover.c * cw + 0.5} y={top + hover.r * ch + 0.5} width={cw - 1} height={ch - 1} rx={3.5} fill="none" stroke="var(--ink)" strokeWidth={1.5} />}
        <g
          role="slider"
          tabIndex={0}
          aria-label={t('tune.phase.wipe')}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(pos * 100)}
          onKeyDown={key}
          className="cursor-ew-resize outline-none"
        >
          <line x1={wx} x2={wx} y1={top - 4} y2={top + plotH + 4} stroke="var(--ink)" strokeWidth={2} />
          <rect x={wx - 14} y={top + plotH / 2 - 12} width={28} height={24} rx={12} fill="var(--surface)" stroke="var(--ink)" strokeWidth={1.5} />
          <path d={`M${wx - 5},${top + plotH / 2 - 4}l-4,4l4,4M${wx + 5},${top + plotH / 2 - 4}l4,4l-4,4`} fill="none" stroke="var(--ink)" strokeWidth={1.6} strokeLinecap="round" strokeLinejoin="round" />
        </g>
      </svg>
      {hc && hover && (
        <div
          className="pointer-events-none absolute z-10 rounded-lg bg-surface px-2.5 py-1.5 text-[12px] leading-snug whitespace-nowrap"
          style={{ left: Math.min(width - 210, HL + hover.c * cw + cw + 6), top: Math.max(0, top + hover.r * ch - 10), boxShadow: 'var(--shadow-overlay)' }}
        >
          <div className="text-ink-3">
            H{map.rows[hover.r].h} {map.rows[hover.r].dir > 0 ? '+' : '−'} · {fmtSpeed(map.speeds[hover.c])} {t('tune.phase.unit_mms')}
          </div>
          <div>
            <b className="num">{fmtUm(hc.before)}</b> <span className="text-ink-3">{t('tune.phase.before')}</span> → <b className="num">{fmtUm(hc.after)}</b> <span className="text-ink-3">{t('tune.phase.after')}</span> <span className="text-ink-3">{'µm' /* i18n-ignore: a unit */}</span>
          </div>
          {!hc.ok && hc.why && <div className="text-ink-3">{t('tune.phase.kept_none', { why: whyText(hc.why) })}</div>}
        </div>
      )}
    </div>
  )
}
