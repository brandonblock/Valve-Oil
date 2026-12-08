// Motion's scope: the toolbar, the spectrum with its big frequency readout and peak markers, the waterfall and the
// traces, drawn from the live frames on Motion's one animation frame.
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ArrowUpToLine, Pause, Play } from 'lucide-react'
import type { LiveAccel } from './useLiveAccel'
import type { FrameLoop } from './frame-loop'
import type { Plane } from './live-data'
import { levelPower, type LivePeak } from './live-protocol'
import { readPalette, SpectrumRenderer, TracesRenderer, WaterfallRenderer, type Palette } from './renderers'
import { fmtPow, quieterSide } from './scales'
import { locale, t } from '../../../i18n'
import { tr } from '../../../i18n/rich'

const b = (c: ReactNode) => <b>{c}</b>

export type HudSource = { label: string; freq: 'excitation' | 'peak' | number }

export function Scope({
  live,
  loop,
  tag,
  tagMuted,
  chip,
  hud,
  fmax,
  showResponse,
  veil,
}: {
  live: LiveAccel
  loop: FrameLoop
  tag: string
  tagMuted?: boolean
  chip: string | null
  hud: HudSource
  fmax: number
  showResponse: boolean
  veil: ReactNode
}) {
  const [axes, setAxes] = useState<Record<Plane, boolean>>({ sum: true, x: true, y: true, z: false })
  const [peakHold, setPeakHold] = useState(false)
  const [frozen, setFrozen] = useState(false)
  const spectrum = useRef<HTMLCanvasElement>(null)
  const waterfall = useRef<HTMLCanvasElement>(null)
  const traces = useRef<HTMLCanvasElement>(null)
  const hudBox = useRef<HTMLDivElement>(null)
  const hudValue = useRef<HTMLSpanElement>(null)
  const readout = useRef<HTMLDivElement>(null)
  const hover = useRef<number | null>(null)
  const stats = useStats(live)

  // What the animation frame reads, kept current without restarting it.
  const opts = useRef({ axes, peakHold, frozen, fmax, showResponse, hud, peaks: live.peaks as LivePeak[] })
  opts.current = { axes, peakHold, frozen, fmax, showResponse, hud, peaks: live.peaks }
  const data = live.data
  data.frozen = frozen

  useEffect(() => {
    const sp = new SpectrumRenderer()
    const wf = new WaterfallRenderer()
    const tr = new TracesRenderer()
    let pal: Palette | null = null
    let side: 'left' | 'right' = 'right'
    let lastValue = ''
    let sideCheck = 0
    const now = t('motion.scope.now')
    const ago = (s: number) => t('motion.scope.seconds_ago', { seconds: s })
    return loop.add((time, dt) => {
      const o = opts.current
      if (!spectrum.current || !waterfall.current || !traces.current) return
      pal ??= readPalette(spectrum.current)
      data.tick(time)
      const f = data.spectrum
      const g = sp.draw(spectrum.current, data, { fmin: 0, fmax: o.fmax, axes: o.axes, peakHold: o.peakHold, peaks: o.peaks, excitation: f?.freq ?? null, response: o.showResponse, hoverX: hover.current }, pal, dt)
      wf.draw(waterfall.current, data, 0, o.fmax, pal, dt, o.frozen, (s) => (s ? ago(s) : now))
      tr.draw(traces.current, data, pal, time, o.frozen)

      // The big readout: the excitation while one is set, else the strongest peak.
      let value: number | null = null
      if (typeof o.hud.freq === 'number') value = o.hud.freq
      else if (o.hud.freq === 'excitation') value = f?.freq ?? null
      else value = o.peaks.reduce<LivePeak | null>((best, p) => (!best || p.power > best.power ? p : best), null)?.freq ?? null
      const text = value != null ? value.toFixed(1) : ''
      if (hudValue.current && hudBox.current && text !== lastValue) {
        lastValue = text
        hudValue.current.textContent = text
        hudBox.current.style.opacity = text ? '1' : '0'
      }
      if (g && hudBox.current && time - sideCheck > 500) {
        sideCheck = time
        const next = quieterSide(data.shown.sum, g.i0, g.i1, side)
        if (next !== side) {
          side = next
          hudBox.current.className = `motion-hud ${side}`
        }
      }

      const r = readout.current
      if (r) {
        if (g?.hoverBin != null && f) {
          const i = g.hoverBin
          const hz = (i * data.binWidth).toFixed(1)
          r.style.display = 'block'
          r.innerHTML = `<b>${hz} Hz</b>&nbsp; <span style="color:var(--sx)">X ${fmtPow(levelPower(f.x[i]))}</span> · <span style="color:var(--sy)">Y ${fmtPow(levelPower(f.y[i]))}</span> · <span style="color:var(--sz)">Z ${fmtPow(levelPower(f.z[i]))}</span>`
          const w = spectrum.current.clientWidth
          r.style.left = `${Math.min(w - r.offsetWidth - 6, (hover.current ?? 0) + 12)}px`
        } else r.style.display = 'none'
      }
    })
  }, [loop, data])

  const toggle = (k: Plane) => setAxes((a) => ({ ...a, [k]: !a[k] }))
  const axisChips: [Plane, string][] = [
    ['sum', t('motion.scope.sum')],
    ['x', 'X'],
    ['y', 'Y'],
    ['z', 'Z'],
  ]
  const rate = stats.rate ? Math.round(stats.rate).toLocaleString(locale()) : '—'
  return (
    <div className="motion-screen">
      <div className="motion-toolbar">
        <span className={`motion-tag ${tagMuted ? 'muted' : ''}`}>{tag}</span>
        <span className="motion-stat num">
          {chip && <span className="motion-chip">{chip}</span>}
          <span>
            <b>{rate}</b> Hz
          </span>
          <span className={stats.overflows ? 'warn' : ''}>{tr('motion.scope.overflows', { count: stats.overflows }, { b })}</span>
          {stats.readErrors > 0 && <span className="warn">{tr('motion.scope.read_errors', { count: stats.readErrors }, { b })}</span>}
          {stats.dropped > 0 && <span className="warn">{tr('motion.scope.dropped', { count: stats.dropped }, { b })}</span>}
        </span>
        <span className="flex-1" />
        <span className="flex flex-none items-center gap-1.5">
          {axisChips.map(([k, label]) => (
            <button key={k} type="button" className={`motion-ax ${k} ${axes[k] ? 'on' : ''}`} aria-pressed={axes[k]} onClick={() => toggle(k)}>
              <i />
              {label}
            </button>
          ))}
          <button
            type="button"
            className={`iconbtn ${peakHold ? 'on' : ''}`}
            title={t('motion.scope.peak_hold')}
            aria-label={t('motion.scope.peak_hold')}
            aria-pressed={peakHold}
            onClick={() => {
              data.resetHold()
              setPeakHold((p) => !p)
            }}
          >
            <ArrowUpToLine size={16} />
          </button>
          <button type="button" className={`iconbtn ${frozen ? 'on' : ''}`} title={frozen ? t('motion.scope.unfreeze') : t('motion.scope.freeze')} aria-label={frozen ? t('motion.scope.unfreeze') : t('motion.scope.freeze')} aria-pressed={frozen} onClick={() => setFrozen((f) => !f)}>
            {frozen ? <Play size={16} /> : <Pause size={16} />}
          </button>
        </span>
      </div>
      <div className="relative">
        <div className="motion-plot">
          <div ref={hudBox} className="motion-hud right" style={{ opacity: 0 }} aria-live="off">
            <div className="l">{hud.label}</div>
            <div className="f">
              <span ref={hudValue} />
              <small>Hz</small>
            </div>
          </div>
          <canvas
            ref={spectrum}
            className="motion-spectrum"
            role="img"
            aria-label={t('motion.scope.spectrum')}
            onPointerMove={(e) => {
              if (e.pointerType === 'touch') return
              hover.current = e.clientX - e.currentTarget.getBoundingClientRect().left
            }}
            onPointerLeave={() => (hover.current = null)}
          />
          <div ref={readout} className="motion-readout" />
        </div>
        <div className="motion-plot">
          <canvas ref={waterfall} className="motion-waterfall" role="img" aria-label={t('motion.scope.waterfall')} />
        </div>
        <div className="motion-plot">
          <canvas ref={traces} className="motion-traces" role="img" aria-label={t('motion.scope.traces')} />
        </div>
        {veil && <div className="motion-veil">{veil}</div>}
      </div>
    </div>
  )
}

/** The chip's measured rate and error counts, read twice a second. */
function useStats(live: LiveAccel) {
  const [stats, setStats] = useState({ rate: 0, overflows: 0, readErrors: 0, dropped: 0 })
  useEffect(() => {
    const id = setInterval(() => {
      const f = live.data.spectrum
      if (!f) return
      setStats((s) => (s.rate === f.sampleRate && s.overflows === f.overflows && s.readErrors === f.readErrors && s.dropped === f.dropped ? s : { rate: f.sampleRate, overflows: f.overflows, readErrors: f.readErrors, dropped: f.dropped }))
    }, 500)
    return () => clearInterval(id)
  }, [live.data])
  return stats
}

