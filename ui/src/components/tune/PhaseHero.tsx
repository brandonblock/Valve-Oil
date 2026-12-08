// The top of a phase correction report: the motor ring, the headline number, and the toolhead trace.
import { useEffect, useMemo, useRef, useState } from 'react'
import { RotateCcw } from 'lucide-react'
import { Segmented } from '../ui'
import { useWidth } from './common'
import { AFTER, BEFORE, Caption, DASH, fmtPct, fmtSpeed, fmtUm } from './PhaseCharts'
import { prefersReducedMotion, useTween } from './phase-anim'
import { countUp, niceDown, ringPoints, toolheadTrace, type Headline, type Ring } from './phase-math'
import { t } from '../../i18n'

const smooth = (pts: [number, number][]) => `M${pts.map(([x, y]) => `${x.toFixed(2)},${y.toFixed(2)}`).join('L')}Z`

/**
 * A value that eases to its target whenever the target changes. On mount, and whenever `run` changes, it starts again
 * from 0 and eases to the target after `delay`.
 */
function useMorph(target: number, ms: number, delay: number, run: number): number {
  const reduced = prefersReducedMotion()
  const [v, setV] = useState(() => (reduced ? target : 0))
  const cur = useRef(v)
  const lastRun = useRef<number | null>(null)
  useEffect(() => {
    if (prefersReducedMotion()) {
      cur.current = target
      setV(target)
      return
    }
    const restart = lastRun.current !== run
    lastRun.current = run
    const from = restart ? 0 : cur.current
    const wait = restart ? delay : 0
    let start = 0
    let frame = 0
    const step = (now: number) => {
      if (!start) start = now
      const u = Math.min(1, Math.max(0, (now - start - wait) / ms))
      const e = u < 0.5 ? 4 * u * u * u : 1 - (-2 * u + 2) ** 3 / 2
      cur.current = from + (target - from) * e
      setV(cur.current)
      if (u < 1) frame = requestAnimationFrame(step)
    }
    frame = requestAnimationFrame(step)
    return () => cancelAnimationFrame(frame)
  }, [target, ms, delay, run])
  return v
}

/**
 * One electrical cycle of the motor as a circle bent by its estimated position error. It morphs once from before
 * (lumpy) to after (close to round) when the report opens; the switch and Replay run it again.
 */
export function MotorRing({ ring, size = 260 }: { ring: Ring; size?: number }) {
  const [side, setSide] = useState<'before' | 'after'>('after')
  const [run, setRun] = useState(0)
  const tt = useMorph(side === 'after' ? 1 : 0, 2200, 700, run)
  const replay = () => {
    setSide('after')
    setRun((r) => r + 1)
  }
  const c = size / 2
  const r = size * 0.36
  const before = useMemo(() => smooth(ringPoints(ring, 0, r, c, c)), [ring, r, c])
  const now = smooth(ringPoints(ring, tt, r, c, c))
  const moving = tt > 0.001 && tt < 0.999
  // A short trail of where the outline just was, only while it moves.
  const trail = moving ? [0.06, 0.12, 0.18, 0.24].map((d) => Math.max(0, tt - d)).filter((x, i, a) => a.indexOf(x) === i && x < tt) : []
  // Spokes from the true circle out or in to the outline: the lumps, which shrink as the ring settles.
  const scale = (r / ring.radiusUm) * ring.factor
  const spokes = ring.theta.filter((_, i) => i % 4 === 0 && i < ring.theta.length - 1).map((th, k) => {
    const i = k * 4
    const e = (ring.before[i] + (ring.after[i] - ring.before[i]) * tt) * scale
    return { x1: c + r * Math.sin(th), y1: c - r * Math.cos(th), x2: c + (r + e) * Math.sin(th), y2: c - (r + e) * Math.cos(th) }
  })
  const ticks = [0, 1, 2, 3].map((k) => {
    const a = (k * Math.PI) / 2
    return { k, lx: c + (r + 34) * Math.sin(a), ly: c - (r + 34) * Math.cos(a), x1: c + (r - 5) * Math.sin(a), y1: c - (r - 5) * Math.cos(a), x2: c + (r + 5) * Math.sin(a), y2: c - (r + 5) * Math.cos(a) }
  })
  const mix = (u: number) => `color-mix(in oklab, ${AFTER} ${Math.round(u * 100)}%, ${BEFORE})`
  const mixed = mix(tt)
  const glow = Math.sin(Math.PI * tt)
  return (
    <div className="grid justify-items-center gap-2">
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={t('tune.phase.ring_label', { factor: ring.factor })} className="max-w-full overflow-visible">
        <defs>
          <radialGradient id="pc-ring-glow">
            <stop offset="55%" stopColor={mixed} stopOpacity={0} />
            <stop offset="100%" stopColor={mixed} stopOpacity={0.24} />
          </radialGradient>
        </defs>
        <circle cx={c} cy={c} r={r} fill="none" stroke="var(--line-strong)" />
        {ticks.map((k) => (
          <g key={k.k}>
            <line x1={k.x1} y1={k.y1} x2={k.x2} y2={k.y2} stroke="var(--ink-3)" strokeWidth={1} />
            <text x={k.lx} y={k.ly + 4} textAnchor="middle" fontSize={10.5} fill="var(--ink-3)">
              {t('tune.phase.full_step', { n: k.k })}
            </text>
          </g>
        ))}
        <path d={`${before}${now}`} fill={BEFORE} fillOpacity={0.18 * tt} fillRule="evenodd" stroke="none" />
        <g stroke={mixed} strokeWidth={1.4} strokeLinecap="round" opacity={0.25 + 0.55 * (1 - tt)}>
          {spokes.map((p, i) => (
            <line key={i} x1={p.x1} y1={p.y1} x2={p.x2} y2={p.y2} />
          ))}
        </g>
        <path
          d={before}
          fill="none"
          stroke={BEFORE}
          strokeWidth={1.8}
          strokeDasharray={tt > 0.001 ? DASH : undefined}
          opacity={0.5 + 0.5 * (1 - tt)}
          style={glow > 0.02 ? { filter: `drop-shadow(0 0 ${(6 * glow).toFixed(1)}px color-mix(in oklab, ${BEFORE} 70%, transparent))` } : undefined}
        />
        {trail.map((u, i) => (
          <path key={i} d={smooth(ringPoints(ring, u, r, c, c))} fill="none" stroke={mix(u)} strokeWidth={1.6} opacity={0.32 - i * 0.07} />
        ))}
        <path d={now} fill="url(#pc-ring-glow)" stroke={mixed} strokeWidth={2.6} strokeLinejoin="round" style={{ filter: `drop-shadow(0 0 ${(2 + 6 * tt).toFixed(1)}px color-mix(in oklab, ${mixed} 45%, transparent))` }} />
        <text x={c} y={c - 6} textAnchor="middle" fontSize={24} fontWeight={700} fill="var(--ink)">
          {tt > 0.5 ? t('tune.phase.after') : t('tune.phase.before')}
        </text>
        <text x={c} y={c + 13} textAnchor="middle" fontSize={11} fill="var(--ink-3)" className="num">
          {fmtSpeed(ring.speed)} {t('tune.phase.unit_mms')}
        </text>
        <text x={c} y={c + 28} textAnchor="middle" fontSize={11} fontWeight={600} fill="var(--ink-2)" className="num">
          {t('tune.phase.ring_factor', { factor: ring.factor.toLocaleString('en-US') })}
        </text>
      </svg>
      <div className="flex flex-wrap items-center justify-center gap-2">
        <Segmented
          value={side}
          onChange={setSide}
          label={t('tune.phase.ring_side')}
          options={[
            { value: 'before', label: t('tune.phase.before') },
            { value: 'after', label: t('tune.phase.after') },
          ]}
        />
        <button type="button" className="btn btn-sm btn-ghost" onClick={replay}>
          <RotateCcw size={13} /> {t('tune.phase.replay')}
        </button>
      </div>
      <Caption>{t('tune.phase.ring_caption', { factor: ring.factor.toLocaleString('en-US') })}</Caption>
    </div>
  )
}

/** The headline: vibration removed or expected, counting up once, with its interval and the weakest speed. */
export function HeadlineFigure({ h, kind }: { h: Headline; kind: 'calibration' | 'verify' }) {
  const [p] = useTween(1500, h.change, 250, (u) => u)
  const shown = countUp(h.change, p)
  return (
    <div className="grid content-center justify-items-center gap-1 py-2 text-center">
      <span className="section-label">{kind === 'verify' ? t('tune.phase.headline_removed') : t('tune.phase.headline_expected')}</span>
      <span className="text-[56px] leading-none font-semibold tracking-tight" aria-live="off">
        {fmtPct(shown)}
      </span>
      <span className="text-[13px] text-ink-2">{t('tune.phase.headline_um', { off: fmtUm(h.offUm), on: fmtUm(h.onUm) })}</span>
      {h.ci && <span className="num text-[12.5px] text-ink-3">{t('tune.phase.ci_range', { lo: fmtPct(h.ci[0]), hi: fmtPct(h.ci[1]) })}</span>}
      {h.worst && <span className="text-[12.5px] text-ink-3">{t('tune.phase.weakest', { speed: fmtSpeed(h.worst.speed), change: fmtPct(h.worst.change) })}</span>}
      {h.band != null && <span className="text-[12.5px] text-ink-3">{t('tune.phase.all_vibration', { change: fmtPct(h.band) })}</span>}
      <Caption>{kind === 'verify' ? t('tune.phase.headline_caption_verify') : t('tune.phase.headline_caption_cal')}</Caption>
    </div>
  )
}

/**
 * A strip of the toolhead's shake along its motor over a few electrical cycles at one speed, built from the measured
 * harmonics: off on top, on below, on one scale, each drawing itself in once.
 */
export function ToolheadTrace({ off, on, speed, periodMm, cycles = 3, offLabel, onLabel }: { off: { h: number; p: [number, number] }[]; on: { h: number; p: [number, number] }[]; speed: number; periodMm: number; cycles?: number; offLabel: string; onLabel: string }) {
  const [wrap, width] = useWidth<HTMLDivElement>()
  const [draw, replay] = useTween(1600, `${speed}`, 400, (u) => u)
  const a = useMemo(() => toolheadTrace(off, cycles), [off, cycles])
  const b = useMemo(() => toolheadTrace(on, cycles), [on, cycles])
  const peak = Math.max(1e-6, ...a.map(Math.abs), ...b.map(Math.abs))
  const lane = 68
  const height = lane * 2 + 44
  const left = 44
  const plotW = Math.max(80, width - left - 8)
  const scale = (lane / 2 - 6) / peak
  const bar = niceDown(peak)
  const path = (ys: number[], mid: number) => {
    const n = Math.max(2, Math.round(ys.length * draw))
    return ys
      .slice(0, n)
      .map((y, i) => `${i ? 'L' : 'M'}${(left + (i / (ys.length - 1)) * plotW).toFixed(1)},${(mid - y * scale).toFixed(1)}`)
      .join('')
  }
  const ms = ((cycles * periodMm) / speed) * 1000
  const lanes = [
    { label: offLabel, ys: a, mid: 18 + lane / 2, color: BEFORE },
    { label: onLabel, ys: b, mid: 18 + lane * 1.5 + 8, color: AFTER },
  ]
  return (
    <div className="min-w-0">
      <div ref={wrap} className="w-full min-w-0 overflow-hidden" style={{ height }}>
        <svg width={width} height={height} className="block" role="img" aria-label={t('tune.phase.trace_label', { speed: fmtSpeed(speed) })}>
          {lanes.map((l) => (
            <g key={l.label}>
              <text x={left} y={l.mid - lane / 2 + 2} fontSize={11.5} fontWeight={700} fill="var(--ink-2)">
                {l.label}
              </text>
              <line x1={left} x2={left + plotW} y1={l.mid} y2={l.mid} stroke="var(--line)" />
              <path d={path(l.ys, l.mid)} fill="none" stroke={l.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
            </g>
          ))}
          <g stroke="var(--ink-3)" strokeWidth={1.2}>
            <line x1={14} x2={14} y1={lanes[0].mid - (bar * scale) / 2} y2={lanes[0].mid + (bar * scale) / 2} />
            <line x1={10} x2={18} y1={lanes[0].mid - (bar * scale) / 2} y2={lanes[0].mid - (bar * scale) / 2} />
            <line x1={10} x2={18} y1={lanes[0].mid + (bar * scale) / 2} y2={lanes[0].mid + (bar * scale) / 2} />
          </g>
          <text x={22} y={lanes[0].mid + 4} fontSize={10.5} fill="var(--ink-3)" className="num">
            {Number(bar.toPrecision(2))}
          </text>
          <text x={22} y={lanes[0].mid + 16} fontSize={10.5} fill="var(--ink-3)">
            {/* i18n-ignore: a unit */}
            {'µm'}
          </text>
          <text x={left + plotW} y={height - 4} textAnchor="end" fontSize={11} fill="var(--ink-3)" className="num">
            {t('tune.phase.trace_time', { ms: ms < 10 ? ms.toFixed(1) : Math.round(ms), cycles })}
          </text>
        </svg>
      </div>
      <div className="flex items-start gap-2">
        <Caption>{t('tune.phase.trace_caption', { speed: fmtSpeed(speed) })}</Caption>
        <span className="flex-1" />
        <button type="button" className="btn btn-sm btn-ghost mt-1" onClick={replay}>
          <RotateCcw size={13} /> {t('tune.phase.replay')}
        </button>
      </div>
    </div>
  )
}
