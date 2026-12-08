// The vibration landscape: displacement over motor speed × frequency as an orbitable 3D surface, off and on, with the
// motor harmonics' ridges along their diagonals, and the change in dB as a flat heat map beside it.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { RotateCcw } from 'lucide-react'
import { Segmented } from '../ui'
import { useTheme } from '../../lib/theme'
import { useWidth } from './common'
import { heatColor } from './ShakeTuneCharts'
import { orbitProject, type OrbitView, type Projected } from './orbit'
import { prefersReducedMotion } from './phase-anim'
import { Caption, ChartHead, ScaleBar, divColor, divStops, fmtSpeed, fmtUm, logTicks } from './PhaseCharts'
import { blendGrid, harmonicHz, type Landscape } from './phase-math'
import { t } from '../../i18n'

const DEFAULT_VIEW: OrbitView = { az: -34, el: 30, zoom: 1.3 }
// On a phone the canvas is narrower than tall, so the surface needs more zoom to fill it.
const viewFor = (width: number): OrbitView => (width < 560 ? { ...DEFAULT_VIEW, zoom: 1.6 } : DEFAULT_VIEW)
const BOX = 0.5
const INFERNO = [0, 0.15, 0.3, 0.45, 0.6, 0.75, 0.9, 1].map((f) => `rgb(${heatColor(f).join(' ')})`)

type Hover = { i: number; j: number; sx: number; sy: number }

/** The landscape's 3D surface with its off/on switch. Opens on off, then sinks to on once. */
export function LandscapeSurface({ land, periodMm, harmonics, height: tall = 380 }: { land: Landscape; periodMm: number; harmonics: number[]; height?: number }) {
  const [wrap, width] = useWidth<HTMLDivElement>()
  const height = width < 560 ? 300 : tall
  const canvas = useRef<HTMLCanvasElement>(null)
  const [view, setView] = useState(DEFAULT_VIEW)
  const narrow = width < 560
  useEffect(() => setView(viewFor(width)), [narrow]) // eslint-disable-line react-hooks/exhaustive-deps
  const [arm, setArm] = useState<'off' | 'on'>(() => (prefersReducedMotion() ? 'on' : 'off'))
  const [blend, setBlend] = useState(arm === 'on' ? 1 : 0)
  const [hover, setHover] = useState<Hover | null>(null)
  const drag = useRef<{ x: number; y: number } | null>(null)
  const cur = useRef(blend)

  // The once-on-open sink to on, after a moment on off.
  useEffect(() => {
    if (prefersReducedMotion()) return
    const id = setTimeout(() => setArm('on'), 1100)
    return () => clearTimeout(id)
  }, [land])
  useEffect(() => {
    const target = arm === 'on' ? 1 : 0
    if (prefersReducedMotion()) {
      cur.current = target
      setBlend(target)
      return
    }
    const from = cur.current
    let start = 0
    let frame = 0
    const step = (now: number) => {
      if (!start) start = now
      const u = Math.min(1, (now - start) / 1600)
      const e = u < 0.5 ? 4 * u * u * u : 1 - (-2 * u + 2) ** 3 / 2
      cur.current = from + (target - from) * e
      setBlend(cur.current)
      if (u < 1) frame = requestAnimationFrame(step)
    }
    frame = requestAnimationFrame(step)
    return () => cancelAnimationFrame(frame)
  }, [arm])

  const grid = useMemo(() => blendGrid(land.off, land.on, blend), [land, blend])
  const lf0 = Math.log(land.freqs[0])
  const lf1 = Math.log(land.freqs[land.freqs.length - 1])
  const ls0 = Math.log(land.speeds[0])
  const ls1 = Math.log(land.speeds[land.speeds.length - 1] || land.speeds[0] * 2)
  const xn = useCallback((f: number) => (Math.log(f) - lf0) / (lf1 - lf0 || 1) - 0.5, [lf0, lf1])
  const yn = useCallback((s: number) => ((Math.log(s) - ls0) / (ls1 - ls0 || 1) - 0.5) * 0.7, [ls0, ls1])
  const zn = useCallback((d: number) => ((d - land.lo) / (land.hi - land.lo || 1) - 0.5) * BOX, [land.lo, land.hi])
  const project = useCallback((f: number, s: number, d: number): Projected => orbitProject(xn(f), yn(s), zn(d), view, width, height), [xn, yn, zn, view, width, height])

  const draw = useCallback(() => {
    const c = canvas.current
    if (!c) return
    const dpr = window.devicePixelRatio || 1
    c.width = Math.round(width * dpr)
    c.height = Math.round(height * dpr)
    const ctx = c.getContext('2d')
    if (!ctx) return
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, width, height)
    const css = getComputedStyle(c)
    const ink = css.getPropertyValue('--ink-3').trim() || '#888'
    const ink2 = css.getPropertyValue('--ink-2').trim() || '#aaa'
    const line = css.getPropertyValue('--line-strong').trim() || '#444'
    const font = '11px Montserrat Variable, Montserrat, sans-serif'
    const ghostInk = css.getPropertyValue('--ink').trim() || '#fff'
    const { freqs, speeds, lo, hi } = land
    const f0 = freqs[0]
    const f1 = freqs[freqs.length - 1]
    const s0 = speeds[0]
    const s1 = speeds[speeds.length - 1]
    const seg = (a: Projected, b: Projected) => {
      ctx.beginPath()
      ctx.moveTo(a.sx, a.sy)
      ctx.lineTo(b.sx, b.sy)
      ctx.stroke()
    }
    // The floor with its frequency and speed lines.
    ctx.lineWidth = 1
    ctx.strokeStyle = line
    ctx.globalAlpha = 0.55
    const fTicks = logTicks(f0, f1, width < 560 ? 120 : 260)
    for (const f of fTicks) seg(project(f, s0, lo), project(f, s1, lo))
    for (const s of speeds) seg(project(f0, s, lo), project(f1, s, lo))
    ctx.globalAlpha = 1
    const corners = [project(f0, s0, lo), project(f1, s0, lo), project(f1, s1, lo), project(f0, s1, lo)]
    ctx.beginPath()
    corners.forEach((p, i) => (i ? ctx.lineTo(p.sx, p.sy) : ctx.moveTo(p.sx, p.sy)))
    ctx.closePath()
    ctx.stroke()
    // The height axis on the corner farthest back.
    const cornerFS: [number, number][] = [
      [f0, s0],
      [f1, s0],
      [f1, s1],
      [f0, s1],
    ]
    const back = cornerFS.reduce((best, k) => (project(k[0], k[1], lo).depth < project(best[0], best[1], lo).depth ? k : best))
    seg(project(back[0], back[1], lo), project(back[0], back[1], hi))
    ctx.fillStyle = ink
    ctx.font = font
    ctx.textAlign = 'right'
    ctx.textBaseline = 'middle'
    for (const d of [lo, hi]) {
      const p = project(back[0], back[1], d)
      ctx.fillText(`${fmtUm(10 ** (d / 20))} µm`, p.sx - 6, p.sy)
    }
    // Frequency labels on the front edge, speed labels on the side edge.
    const frontS = project(f0, s0, lo).depth + project(f1, s0, lo).depth > project(f0, s1, lo).depth + project(f1, s1, lo).depth ? s0 : s1
    const frontF = project(f0, s0, lo).depth + project(f0, s1, lo).depth > project(f1, s0, lo).depth + project(f1, s1, lo).depth ? f0 : f1
    ctx.textAlign = 'center'
    ctx.textBaseline = 'top'
    fTicks.forEach((f, k) => {
      const p = project(f, frontS, lo)
      ctx.fillText(k === fTicks.length - 1 ? `${f} Hz` : String(f), p.sx, p.sy + 5)
    })
    const sideStep = Math.max(1, Math.ceil(speeds.length / (width < 560 ? 4 : 6)))
    speeds.forEach((s, i) => {
      // Every sideStep-th speed and the last, leaving out one that would crowd the last.
      if (i !== speeds.length - 1 && (i % sideStep || speeds.length - 1 - i < sideStep)) return
      const p = project(frontF, s, lo)
      ctx.textAlign = frontF === f0 ? 'right' : 'left'
      ctx.fillText(fmtSpeed(s), p.sx + (frontF === f0 ? -8 : 8), p.sy - 4)
    })

    // The surface, back to front.
    type Quad = { pts: Projected[]; depth: number; fill: string }
    const quads: Quad[] = []
    const pts = grid.map((row, i) => row.map((d, j) => project(freqs[j], speeds[i], d)))
    for (let i = 0; i < speeds.length - 1; i++)
      for (let j = 0; j < freqs.length - 1; j++) {
        const q = [pts[i][j], pts[i][j + 1], pts[i + 1][j + 1], pts[i + 1][j]]
        const d = (grid[i][j] + grid[i][j + 1] + grid[i + 1][j + 1] + grid[i + 1][j]) / 4
        const [r, g, b] = heatColor((d - lo) / (hi - lo || 1))
        quads.push({ pts: q, depth: q.reduce((a, p) => a + p.depth, 0) / 4, fill: `rgb(${r},${g},${b})` })
      }
    quads.sort((a, b) => a.depth - b.depth)
    ctx.lineJoin = 'round'
    for (const q of quads) {
      ctx.beginPath()
      q.pts.forEach((p, k) => (k ? ctx.lineTo(p.sx, p.sy) : ctx.moveTo(p.sx, p.sy)))
      ctx.closePath()
      ctx.fillStyle = q.fill
      ctx.fill()
      ctx.strokeStyle = q.fill
      ctx.lineWidth = 0.6
      ctx.stroke()
    }
    // The motor harmonics' diagonals, riding the surface.
    ctx.lineWidth = 1.3
    ctx.strokeStyle = 'rgba(255,255,255,0.8)'
    ctx.setLineDash([4, 3])
    ctx.font = `700 ${font}`
    ctx.textAlign = 'left'
    ctx.textBaseline = 'middle'
    const placed: { x: number; y: number }[] = []
    harmonics.forEach((h) => {
      // Each ridge rides the crest of the bins its frequency falls between, now and with the correction off. With the
      // correction on, the off ridge stays as a faint line with drops to the surface, so the sink shows.
      const path: Projected[] = []
      const ghost: Projected[] = []
      speeds.forEach((s, i) => {
        const f = harmonicHz(h, s, periodMm)
        if (f < f0 || f > f1) return
        let j = 0
        while (j < freqs.length - 2 && freqs[j + 1] < f) j++
        path.push(project(f, s, Math.max(grid[i][j], grid[i][j + 1]) + 0.5))
        ghost.push(project(f, s, Math.max(land.off[i][j], land.off[i][j + 1]) + 0.5))
      })
      if (path.length < 2) return
      const line = (pts: Projected[]) => {
        ctx.beginPath()
        pts.forEach((p, n) => (n ? ctx.lineTo(p.sx, p.sy) : ctx.moveTo(p.sx, p.sy)))
        ctx.stroke()
      }
      if (blend > 0.02) {
        ctx.setLineDash([])
        ctx.globalAlpha = 0.5 * Math.min(1, blend * 3)
        ctx.lineWidth = 1
        ctx.strokeStyle = ghostInk
        line(ghost)
        ghost.forEach((g, n) => {
          ctx.beginPath()
          ctx.moveTo(g.sx, g.sy)
          ctx.lineTo(path[n].sx, path[n].sy)
          ctx.stroke()
        })
        ctx.globalAlpha = 1
      }
      ctx.setLineDash([4, 3])
      ctx.lineWidth = 1.4
      ctx.strokeStyle = 'rgba(255,255,255,0.85)'
      line(path)
      // Labels at the lines' far ends, staggered so neighbours don't overlap.
      const end = path[path.length - 1]
      ctx.fillStyle = ink2
      let y = end.sy - 6
      while (placed.some((q) => Math.abs(q.x - end.sx) < 24 && Math.abs(q.y - y) < 12)) y -= 13
      placed.push({ x: end.sx, y })
      ctx.fillText(`H${h}`, end.sx + 5, y)
    })
    ctx.setLineDash([])
    if (hover) {
      const p = pts[hover.i]?.[hover.j]
      if (p) {
        ctx.fillStyle = '#fff'
        ctx.strokeStyle = '#0b0b0b'
        ctx.lineWidth = 2
        ctx.beginPath()
        ctx.arc(p.sx, p.sy, 4.5, 0, Math.PI * 2)
        ctx.fill()
        ctx.stroke()
      }
    }
  }, [land, grid, blend, project, width, height, harmonics, periodMm, hover])

  useEffect(draw, [draw])
  useEffect(() => {
    const mo = new MutationObserver(draw)
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
    return () => mo.disconnect()
  }, [draw])
  useEffect(() => {
    const c = canvas.current
    if (!c) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      setView((v) => ({ ...v, zoom: Math.min(3, Math.max(0.5, v.zoom * Math.exp(-e.deltaY * 0.0015))) }))
    }
    c.addEventListener('wheel', onWheel, { passive: false })
    return () => c.removeEventListener('wheel', onWheel)
  }, [])

  const pick = (sx: number, sy: number): Hover | null => {
    let best: (Hover & { d: number }) | null = null
    for (let i = 0; i < land.speeds.length; i++)
      for (let j = 0; j < land.freqs.length; j += 1) {
        const p = project(land.freqs[j], land.speeds[i], grid[i][j])
        const d = Math.hypot(p.sx - sx, p.sy - sy)
        if (d < 14 && (!best || d < best.d)) best = { i, j, sx: p.sx, sy: p.sy, d }
      }
    return best
  }
  const hv = hover ? { f: land.freqs[hover.j], s: land.speeds[hover.i], d: grid[hover.i][hover.j] } : null

  return (
    <div className="min-w-0">
      <ChartHead
        title={t('tune.phase.landscape_title')}
        aside={
          <span className="flex items-center gap-1.5">
            <Segmented
              value={arm}
              onChange={setArm}
              label={t('tune.phase.landscape_switch')}
              options={[
                { value: 'off', label: t('tune.phase.off') },
                { value: 'on', label: t('tune.phase.on') },
              ]}
            />
            <button type="button" className="iconbtn" title={t('tune.phase.reset_view')} aria-label={t('tune.phase.reset_view')} onClick={() => setView(viewFor(width))}>
              <RotateCcw size={14} />
            </button>
          </span>
        }
      />
      <div ref={wrap} className="relative w-full select-none" style={{ height }}>
        <canvas
          ref={canvas}
          style={{ width: '100%', height, touchAction: 'none', cursor: 'grab', display: 'block' }}
          role="img"
          aria-label={t('tune.phase.landscape_label')}
          onPointerDown={(e) => {
            ;(e.target as HTMLElement).setPointerCapture(e.pointerId)
            drag.current = { x: e.clientX, y: e.clientY }
            setHover(null)
          }}
          onPointerMove={(e) => {
            const d = drag.current
            if (d) {
              const dx = e.clientX - d.x
              const dy = e.clientY - d.y
              d.x = e.clientX
              d.y = e.clientY
              setView((v) => ({ ...v, az: v.az + dx * 0.45, el: Math.min(89, Math.max(5, v.el + dy * 0.35)) }))
              return
            }
            if (e.pointerType !== 'mouse') return
            const r = (e.target as HTMLElement).getBoundingClientRect()
            setHover(pick(e.clientX - r.left, e.clientY - r.top))
          }}
          onPointerUp={() => (drag.current = null)}
          onPointerCancel={() => (drag.current = null)}
          onPointerLeave={() => setHover(null)}
          onDoubleClick={() => setView(viewFor(width))}
        />
        {hover && hv && (
          <div className="pointer-events-none absolute z-10 rounded-lg bg-surface px-2.5 py-1.5 text-[12px] leading-snug" style={{ left: Math.min(hover.sx + 12, width - 180), top: Math.max(0, hover.sy - 56), boxShadow: 'var(--shadow-overlay)' }}>
            <div className="num text-ink-2">
              {Math.round(hv.f)} Hz · {fmtSpeed(hv.s)} {t('tune.phase.unit_mms')}
            </div>
            {/* i18n-ignore: a number and its unit */}
            <div className="num font-bold">{`${fmtUm(10 ** (hv.d / 20))} µm`}</div>
          </div>
        )}
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">
        <ScaleBar stops={INFERNO} lo={`${fmtUm(10 ** (land.lo / 20))}`} hi={`${fmtUm(10 ** (land.hi / 20))}`} unit="µm" />
        <span className="text-[11.5px] text-ink-3">{t('tune.phase.landscape_axes')}</span>
        <span className="text-[11.5px] text-ink-3">{t('tune.phase.orbit_hint')}</span>
      </div>
      <Caption>{t('tune.phase.landscape_caption')}</Caption>
    </div>
  )
}

/** The change in dB per speed and frequency bin, on against off, quieter in blue; blank where off was too small. */
export function ChangeHeatmap({ land, periodMm, harmonics, height = 380 }: { land: Landscape; periodMm: number; harmonics: number[]; height?: number }) {
  const [theme] = useTheme()
  const [wrap, width] = useWidth<HTMLDivElement>()
  const canvas = useRef<HTMLCanvasElement>(null)
  const [hover, setHover] = useState<{ i: number; j: number; x: number; y: number } | null>(null)
  const left = 40
  const top = 8
  const bottom = 34
  const plotW = Math.max(80, width - left - 8)
  const plotH = height - top - bottom
  const nf = land.freqs.length
  const ns = land.speeds.length
  useEffect(() => {
    const c = canvas.current
    if (!c) return
    c.width = nf
    c.height = ns
    const ctx = c.getContext('2d')
    if (!ctx) return
    ctx.clearRect(0, 0, nf, ns)
    for (let i = 0; i < ns; i++)
      for (let j = 0; j < nf; j++) {
        const v = land.change[i][j]
        if (!Number.isFinite(v)) continue
        ctx.fillStyle = divColor(theme, v)
        ctx.fillRect(j, ns - 1 - i, 1, 1)
      }
  }, [land, theme, nf, ns])
  const lf0 = Math.log(land.freqs[0])
  const lf1 = Math.log(land.freqs[nf - 1])
  // Bins are log spaced, so log frequency maps linearly onto the image's columns.
  const fx = (f: number) => left + ((Math.log(f) - lf0) / (lf1 - lf0)) * plotW * ((nf - 1) / nf) + plotW / nf / 2
  const sy = (i: number) => top + plotH - ((i + 0.5) / ns) * plotH
  const ticks = logTicks(land.freqs[0], land.freqs[nf - 1], plotW).filter((v) => [20, 50, 100, 200, 500, 1000].includes(v))
  const cell = hover ? land.change[hover.i]?.[hover.j] : null
  return (
    <div className="min-w-0">
      <ChartHead title={t('tune.phase.change_map_title')} />
      <div ref={wrap} className="relative" style={{ height }}>
        <canvas ref={canvas} className="absolute" style={{ left, top, width: plotW, height: plotH, imageRendering: 'pixelated' }} />
        <svg
          width={width}
          height={height}
          className="absolute inset-0 block"
          role="img"
          aria-label={t('tune.phase.change_map_title')}
          onPointerMove={(e) => {
            const r = (e.currentTarget as SVGElement).getBoundingClientRect()
            const j = Math.floor(((e.clientX - r.left - left) / plotW) * nf)
            const i = ns - 1 - Math.floor(((e.clientY - r.top - top) / plotH) * ns)
            setHover(j >= 0 && j < nf && i >= 0 && i < ns ? { i, j, x: e.clientX - r.left, y: e.clientY - r.top } : null)
          }}
          onPointerLeave={() => setHover(null)}
        >
          {land.speeds.map((s, i) => (
            <text key={s} x={left - 6} y={sy(i) + 4} textAnchor="end" fontSize={11} fill="var(--ink-3)" className="num">
              {fmtSpeed(s)}
            </text>
          ))}
          {ticks.map((f) => (
            <text key={f} x={fx(f)} y={top + plotH + 15} textAnchor="middle" fontSize={11} fill="var(--ink-3)" className="num">
              {f}
            </text>
          ))}
          <text x={left + plotW} y={height - 3} textAnchor="end" fontSize={11} fill="var(--ink-3)">
            {t('tune.phase.axis_hz')}
          </text>
          <text x={2} y={height - 3} fontSize={11} fill="var(--ink-3)">
            {t('tune.phase.axis_mms')}
          </text>
          {harmonics.map((h) => {
            const pts = land.speeds.map((s, i) => [harmonicHz(h, s, periodMm), i] as const).filter(([f]) => f >= land.freqs[0] && f <= land.freqs[nf - 1])
            if (pts.length < 2) return null
            return (
              <g key={h}>
                <polyline points={pts.map(([f, i]) => `${fx(f).toFixed(1)},${sy(i).toFixed(1)}`).join(' ')} fill="none" stroke="var(--ink-2)" strokeWidth={1} strokeOpacity={0.75} />
                <text x={Math.min(fx(pts[pts.length - 1][0]) + 4, width - 22)} y={Math.max(11, sy(pts[pts.length - 1][1]) - 4)} fontSize={10.5} fontWeight={700} fill="var(--ink-2)">
                  H{h}
                </text>
              </g>
            )
          })}
        </svg>
        {hover && (
          <div className="pointer-events-none absolute z-10 rounded-lg bg-surface px-2.5 py-1.5 text-[12px] leading-snug whitespace-nowrap" style={{ left: Math.min(hover.x + 12, width - 170), top: Math.max(0, hover.y - 50), boxShadow: 'var(--shadow-overlay)' }}>
            <div className="num text-ink-3">
              {Math.round(land.freqs[hover.j])} Hz · {fmtSpeed(land.speeds[hover.i])} {t('tune.phase.unit_mms')}
            </div>
            {/* i18n-ignore: a number and its unit */}
            <b className="num">{cell != null && Number.isFinite(cell) ? `${cell > 0 ? '+' : cell < 0 ? '−' : ''}${Math.abs(cell).toFixed(1)} dB` : t('tune.phase.too_small')}</b>
          </div>
        )}
      </div>
      <div className="mt-1">
        <ScaleBar stops={divStops(theme)} lo="−10" hi="+10" unit="dB" />
      </div>
      <Caption>{t('tune.phase.change_map_caption')}</Caption>
    </div>
  )
}
