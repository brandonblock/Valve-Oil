// Motion's canvas renderers, ported from mockup C's scope.js: the spectrum with its peak markers and a running test's
// response, the waterfall (painted a row at a time into an offscreen ring), and the traces. Scope.tsx calls them from
// one requestAnimationFrame. Sizes are CSS pixels; the canvases are sized for the device pixel ratio.
import type { LivePeak } from './live-protocol'
import { WATERFALL_ROWS, type LiveData, type Plane } from './live-data'
import { columnBins, decadeTicks, fmtPow, freqTicks, LevelWindow, linear, median, peakText, placePeakLabels, PowerRange } from './scales'
import { levelLog } from './live-protocol'

export const FONT = '"Montserrat Variable", Montserrat, system-ui, sans-serif'

export type Palette = {
  ink: string
  ink3: string
  grid: string
  gridStrong: string
  accent: string
  accent2: string
  accentInk: string
  surface: string
  x: string
  y: string
  z: string
  bg: [number, number, number]
}

export function readPalette(el: Element): Palette {
  const cs = getComputedStyle(el)
  const v = (name: string, fallback: string) => cs.getPropertyValue(name).trim() || fallback
  return {
    ink: v('--ink', '#f0f0f0'),
    ink3: v('--ink-3', '#909dac'),
    grid: v('--grid', 'rgb(255 255 255 / 0.06)'),
    gridStrong: v('--grid-strong', 'rgb(255 255 255 / 0.12)'),
    accent: v('--accent', '#f2b05a'),
    accent2: v('--accent-2', '#e39a3e'),
    accentInk: v('--accent-ink', '#f2b05a'),
    surface: v('--surface', '#161c25'),
    x: v('--sx', '#5b9df0'),
    y: v('--sy', '#2fc48f'),
    z: v('--sz', '#e07fb0'),
    bg: [16, 21, 29],
  }
}

/** Sizes a canvas to its box at the device pixel ratio and returns a context drawing in CSS pixels. */
export function fitCanvas(canvas: HTMLCanvasElement) {
  const dpr = window.devicePixelRatio || 1
  const w = canvas.clientWidth
  const h = canvas.clientHeight
  const W = Math.max(1, Math.round(w * dpr))
  const H = Math.max(1, Math.round(h * dpr))
  if (canvas.width !== W || canvas.height !== H) {
    canvas.width = W
    canvas.height = H
  }
  const ctx = canvas.getContext('2d')!
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  return { ctx, w, h, dpr }
}

function roundRect(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
  ctx.beginPath()
  ctx.moveTo(x + r, y)
  ctx.arcTo(x + w, y, x + w, y + h, r)
  ctx.arcTo(x + w, y + h, x, y + h, r)
  ctx.arcTo(x, y + h, x, y, r)
  ctx.arcTo(x, y, x + w, y, r)
  ctx.closePath()
}

export const SPECTRUM_PAD = { l: 46, r: 14, t: 14, b: 24 }

export type SpectrumOptions = {
  fmin: number
  fmax: number
  axes: Record<Plane, boolean>
  peakHold: boolean
  peaks: LivePeak[]
  /** The excitation frequency to mark, when one is set. */
  excitation: number | null
  /** Draws the running test's response over the spectrum. */
  response: boolean
  /** The pointer's x in CSS pixels, for the crosshair. */
  hoverX: number | null
}

export type SpectrumGeometry = { X: (f: number) => number; Y: (log: number) => number; pw: number; ph: number; i0: number; i1: number; hoverBin: number | null }

export class SpectrumRenderer {
  range = new PowerRange()

  draw(canvas: HTMLCanvasElement, data: LiveData, o: SpectrumOptions, pal: Palette, dt: number): SpectrumGeometry | null {
    const { ctx, w, h } = fitCanvas(canvas)
    const P = SPECTRUM_PAD
    const pw = w - P.l - P.r
    const ph = h - P.t - P.b
    ctx.clearRect(0, 0, w, h)
    const bw = data.binWidth
    const n = data.bins
    const X = linear(o.fmin, o.fmax, P.l, P.l + pw)
    const i0 = Math.max(0, Math.floor(o.fmin / bw))
    const i1 = n ? Math.min(n - 1, Math.ceil(o.fmax / bw)) : 0
    const sum = data.shown.sum
    if (n) {
      let top = -Infinity
      for (let i = i0; i <= i1; i++) {
        if (sum[i] > top) top = sum[i]
        if (o.peakHold && data.hold[i] > top) top = data.hold[i]
      }
      this.range.update(median(sum, Math.max(i0, Math.round(5 / bw)), i1), top, dt)
    }
    const lo = Number.isFinite(this.range.lo) ? this.range.lo : 1
    const hi = this.range.hi
    const Y = (v: number) => P.t + ph - ((Math.max(v, lo) - lo) / (hi - lo)) * ph

    // grid
    ctx.font = `600 10.5px ${FONT}`
    ctx.fillStyle = pal.ink3
    ctx.textAlign = 'right'
    ctx.textBaseline = 'middle'
    ctx.lineWidth = 1
    ctx.strokeStyle = pal.grid
    for (const d of decadeTicks(lo, hi)) {
      const y = Math.round(Y(d)) + 0.5
      ctx.beginPath()
      ctx.moveTo(P.l, y)
      ctx.lineTo(w - P.r, y)
      ctx.stroke()
      ctx.fillText(fmtPow(10 ** d), P.l - 8, y)
    }
    ctx.textAlign = 'center'
    ctx.textBaseline = 'top'
    const ticks = freqTicks(o.fmin, o.fmax, pw)
    for (const f of ticks) {
      const x = Math.round(X(f)) + 0.5
      ctx.beginPath()
      ctx.moveTo(x, P.t)
      ctx.lineTo(x, P.t + ph)
      ctx.stroke()
      const last = f === ticks[ticks.length - 1]
      ctx.textAlign = last ? 'right' : 'center'
      ctx.fillText(last ? `${f} Hz` : String(f), last ? Math.min(w - 2, x + 14) : x, P.t + ph + 7)
    }
    if (!n) return { X, Y, pw, ph, i0, i1, hoverBin: null }

    ctx.save()
    ctx.beginPath()
    ctx.rect(P.l, P.t - 2, pw, ph + 2)
    ctx.clip()

    // excitation band
    if (o.excitation != null && o.excitation >= o.fmin && o.excitation <= o.fmax) {
      const x = X(o.excitation)
      const g = ctx.createLinearGradient(0, P.t, 0, P.t + ph)
      g.addColorStop(0, 'rgba(242,176,90,0)')
      g.addColorStop(1, 'rgba(242,176,90,0.22)')
      ctx.fillStyle = g
      ctx.fillRect(x - 6, P.t, 12, ph)
      ctx.strokeStyle = pal.accent2
      ctx.setLineDash([3, 3])
      ctx.beginPath()
      ctx.moveTo(Math.round(x) + 0.5, P.t)
      ctx.lineTo(Math.round(x) + 0.5, P.t + ph)
      ctx.stroke()
      ctx.setLineDash([])
    }

    const path = (arr: Float32Array) => {
      ctx.beginPath()
      for (let i = i0; i <= i1; i++) {
        const x = X(i * bw)
        const y = Y(arr[i])
        if (i === i0) ctx.moveTo(x, y)
        else ctx.lineTo(x, y)
      }
    }
    if (o.axes.sum) {
      path(sum)
      ctx.lineTo(X(i1 * bw), P.t + ph)
      ctx.lineTo(X(i0 * bw), P.t + ph)
      ctx.closePath()
      const g = ctx.createLinearGradient(0, P.t, 0, P.t + ph)
      g.addColorStop(0, 'rgba(242,176,90,0.55)')
      g.addColorStop(1, 'rgba(242,176,90,0.03)')
      ctx.fillStyle = g
      ctx.fill()
      path(sum)
      ctx.strokeStyle = pal.accent2
      ctx.lineWidth = 1.6
      ctx.stroke()
    }
    ctx.globalAlpha = 0.9
    for (const [k, col] of [
      ['x', pal.x],
      ['y', pal.y],
      ['z', pal.z],
    ] as const) {
      if (!o.axes[k]) continue
      path(data.shown[k])
      ctx.strokeStyle = col
      ctx.lineWidth = 1.2
      ctx.stroke()
    }
    ctx.globalAlpha = 1
    if (o.peakHold) {
      path(data.hold)
      ctx.setLineDash([2, 3])
      ctx.strokeStyle = pal.ink3
      ctx.lineWidth = 1
      ctx.stroke()
      ctx.setLineDash([])
    }

    // the running test's response, as a glowing line scaled to sit just under the top
    const r = data.response
    if (o.response && r) {
      let max = 0
      for (let i = i0; i <= i1; i++) if (r.seen[i] && r.power[i] > max) max = r.power[i]
      if (max > 0) {
        const scale = hi - Math.log10(3) - Math.log10(max)
        // Stretches not yet measured break the line, as a hold's jumps leave them.
        ctx.beginPath()
        let joined = false
        // Up to the excitation: the bins just past it are measured before the response there has risen.
        const end = r.sweep ? Math.min(i1, Math.floor(r.freq / bw) + 1) : i1
        for (let i = i0; i <= end; i++) {
          if (!r.seen[i]) {
            joined = false
            continue
          }
          const x = X(i * bw)
          const y = Y(Math.log10(Math.max(r.power[i], 1e-12)) + scale)
          if (joined) ctx.lineTo(x, y)
          else {
            ctx.moveTo(x, y)
            joined = true
          }
        }
        ctx.strokeStyle = '#fff4dc'
        ctx.lineWidth = 2.4
        ctx.shadowColor = 'rgba(242,176,90,0.9)'
        ctx.shadowBlur = 10
        ctx.stroke()
        ctx.shadowBlur = 0
      }
    }
    ctx.restore()

    // peak markers, on the drawn sum near each peak
    const marks = o.peaks
      .filter((p) => p.freq >= o.fmin && p.freq <= o.fmax)
      .map((p) => {
        const c = Math.round(p.freq / bw)
        let best = -Infinity
        for (let i = Math.max(0, c - 2); i <= Math.min(n - 1, c + 2); i++) best = Math.max(best, sum[i])
        return { x: X(p.freq), y: Y(best), text: peakText(p.freq) }
      })
    ctx.font = `700 11px ${FONT}`
    const labels = placePeakLabels(marks, (t) => ctx.measureText(t).width, P.t + 1, P.t + ph)
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    for (const l of labels) {
      ctx.fillStyle = pal.surface
      ctx.strokeStyle = pal.accent
      ctx.lineWidth = 1
      roundRect(ctx, l.x - l.width / 2, l.y - 9, l.width, 18, 9)
      ctx.fill()
      ctx.stroke()
      ctx.fillStyle = pal.accentInk
      ctx.fillText(l.text, l.x, l.y + 0.5)
      ctx.fillStyle = pal.accent2
      ctx.beginPath()
      ctx.arc(l.x, l.dotY, 2.6, 0, Math.PI * 2)
      ctx.fill()
    }

    let hoverBin: number | null = null
    if (o.hoverX != null && o.hoverX > P.l && o.hoverX < w - P.r) {
      const f = o.fmin + ((o.hoverX - P.l) / pw) * (o.fmax - o.fmin)
      hoverBin = Math.max(0, Math.min(n - 1, Math.round(f / bw)))
      ctx.strokeStyle = pal.ink3
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.moveTo(Math.round(o.hoverX) + 0.5, P.t)
      ctx.lineTo(Math.round(o.hoverX) + 0.5, P.t + ph)
      ctx.stroke()
    }
    return { X, Y, pw, ph, i0, i1, hoverBin }
  }
}

function lut(stops: [number, [number, number, number]][]) {
  const out = new Uint8ClampedArray(256 * 3)
  for (let i = 0; i < 256; i++) {
    const t = i / 255
    let k = 0
    while (k < stops.length - 2 && t > stops[k + 1][0]) k++
    const [t0, c0] = stops[k]
    const [t1, c1] = stops[k + 1]
    const u = Math.max(0, Math.min(1, (t - t0) / (t1 - t0)))
    for (let j = 0; j < 3; j++) out[i * 3 + j] = c0[j] + (c1[j] - c0[j]) * u
  }
  return out
}
/** Mockup C's dark waterfall colours: night, violet, rose, ember, amber, white-hot. */
export const WATERFALL_LUT = lut([
  [0, [16, 21, 29]],
  [0.25, [40, 30, 78]],
  [0.5, [146, 46, 92]],
  [0.72, [227, 110, 60]],
  [0.88, [242, 176, 90]],
  [1, [255, 246, 220]],
])

export const WATERFALL_PAD = { l: 46, r: 14, t: 4, b: 4 }
/** Seconds the waterfall shows. */
export const WATERFALL_SECONDS = 10
const ROWS_PER_SECOND = 10

/**
 * The waterfall, newest row on top, its frequencies lined up with the spectrum's. Rows are painted once each into an
 * offscreen ring of device-pixel columns; every frame draws the ring's two halves onto the canvas.
 */
export class WaterfallRenderer {
  levels = new LevelWindow()
  private off: HTMLCanvasElement | OffscreenCanvas | null = null
  private octx: CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D | null = null
  private row: ImageData | null = null
  private painted = 0
  private key = ''
  private cols: Float32Array = new Float32Array(0)
  private readonly rows = WATERFALL_SECONDS * ROWS_PER_SECOND

  private makeCanvas(w: number, h: number) {
    if (typeof OffscreenCanvas !== 'undefined') return new OffscreenCanvas(w, h)
    const c = document.createElement('canvas')
    c.width = w
    c.height = h
    return c
  }

  private paintRow(data: LiveData, index: number) {
    const octx = this.octx!
    const img = this.row!
    const px = img.data
    const W = img.width
    const src = data.rows[index % WATERFALL_ROWS]
    const { lo, hi } = this.levels
    const span = hi - lo || 1
    const L = WATERFALL_LUT
    for (let x = 0; x < W; x++) {
      const p = x * 4
      let k = 0
      if (src) {
        const b = this.cols[x]
        const i = b | 0
        const fr = b - i
        const a = levelLog(src[i])
        const c = i + 1 < src.length ? levelLog(src[i + 1]) : a
        const v = a + (c - a) * fr
        k = Math.max(0, Math.min(255, Math.round(((v - lo) / span) * 255)))
      }
      px[p] = L[k * 3]
      px[p + 1] = L[k * 3 + 1]
      px[p + 2] = L[k * 3 + 2]
      px[p + 3] = 255
    }
    // Newest rows go upwards through the ring, so reading down from the newest is reading back in time.
    const y = this.rows - 1 - (index % this.rows)
    octx.putImageData(img, 0, y)
  }

  draw(canvas: HTMLCanvasElement, data: LiveData, fmin: number, fmax: number, pal: Palette, dt: number, frozen: boolean, label: (seconds: number) => string) {
    const { ctx, w, h, dpr } = fitCanvas(canvas)
    const P = WATERFALL_PAD
    const pw = Math.max(1, w - P.l - P.r)
    const ph = Math.max(1, h - P.t - P.b)
    const W = Math.max(1, Math.round(pw * dpr))
    const n = data.bins
    const key = `${W}|${fmin}|${fmax}|${n}|${data.binWidth}`
    if (key !== this.key || !this.off) {
      this.key = key
      this.off = this.makeCanvas(W, this.rows)
      this.octx = this.off.getContext('2d') as CanvasRenderingContext2D
      this.row = this.octx.createImageData(W, 1)
      this.cols = columnBins(W, fmin, fmax, data.binWidth, Math.max(1, n))
      this.octx.fillStyle = `rgb(${pal.bg.join(',')})`
      this.octx.fillRect(0, 0, W, this.rows)
      // Paint what's kept, oldest first.
      this.painted = Math.max(0, data.rowCount - Math.min(this.rows, WATERFALL_ROWS))
    }
    if (!frozen && data.rowCount > this.painted && n) {
      const newest = data.rows[(data.rowCount - 1) % WATERFALL_ROWS]
      if (newest) {
        const i0 = Math.max(0, Math.floor(fmin / data.binWidth))
        const i1 = Math.min(n - 1, Math.ceil(fmax / data.binWidth))
        let top = -Infinity
        const logs = new Float32Array(i1 - i0 + 1)
        for (let i = i0; i <= i1; i++) {
          const v = levelLog(newest[i])
          logs[i - i0] = v
          if (v > top) top = v
        }
        this.levels.update(median(logs, Math.round(5 / data.binWidth)), top, dt)
      }
      for (let i = Math.max(this.painted, data.rowCount - this.rows); i < data.rowCount; i++) this.paintRow(data, i)
      this.painted = data.rowCount
    }
    ctx.clearRect(0, 0, w, h)
    ctx.fillStyle = `rgb(${pal.bg.join(',')})`
    ctx.fillRect(P.l, P.t, pw, ph)
    if (this.off) {
      // The newest row sits at `top` in the ring; draw from there down, then the wrapped part.
      const top = this.painted ? this.rows - 1 - ((this.painted - 1) % this.rows) : 0
      const rowPx = ph / this.rows
      ctx.imageSmoothingEnabled = true
      const a = this.rows - top
      ctx.drawImage(this.off, 0, top, W, a, P.l, P.t, pw, a * rowPx)
      if (top > 0) ctx.drawImage(this.off, 0, 0, W, top, P.l, P.t + a * rowPx, pw, top * rowPx)
    }
    ctx.font = `600 10.5px ${FONT}`
    ctx.fillStyle = pal.ink3
    ctx.textAlign = 'right'
    ctx.textBaseline = 'middle'
    for (let s = 0; s <= WATERFALL_SECONDS; s += 5) {
      const y = P.t + (s / WATERFALL_SECONDS) * ph
      ctx.fillText(label(s), P.l - 8, Math.max(P.t + 6, Math.min(y, P.t + ph - 6)))
    }
  }
}

export const TRACES_LEFT = 34

/** Each axis's last seconds in its own lane, scrolling smoothly a frame behind the newest samples. */
export class TracesRenderer {
  private scale = { x: 200, y: 200, z: 200 }

  draw(canvas: HTMLCanvasElement, data: LiveData, pal: Palette, now: number, frozen: boolean) {
    const { ctx, w, h } = fitCanvas(canvas)
    ctx.clearRect(0, 0, w, h)
    const axes = ['x', 'y', 'z'] as const
    const lh = h / axes.length
    const rate = data.traceRate
    const n = data.traces.x.length
    // One frame (0.1 s) behind the newest sample, advancing with the clock until the next frame comes.
    const lag = rate * 0.1
    const elapsed = frozen ? 0 : Math.min(1.5 * lag, ((now - data.tracesAt) / 1000) * rate)
    const head = Math.min(data.written, data.written - lag + elapsed)
    const span = n - Math.ceil(lag * 1.5) - 2
    axes.forEach((b, li) => {
      const ring = data.traces[b]
      const y0 = li * lh + lh / 2
      let m = 0
      for (let k = 0; k < n; k++) m = Math.max(m, Math.abs(ring[k]))
      this.scale[b] = Math.max(120, this.scale[b] * 0.93 + m * 1.15 * 0.07, m * 1.05)
      ctx.strokeStyle = pal.gridStrong
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.moveTo(TRACES_LEFT, Math.round(y0) + 0.5)
      ctx.lineTo(w, Math.round(y0) + 0.5)
      ctx.stroke()
      if (li) {
        ctx.strokeStyle = pal.grid
        ctx.beginPath()
        ctx.moveTo(0, Math.round(li * lh) + 0.5)
        ctx.lineTo(w, Math.round(li * lh) + 0.5)
        ctx.stroke()
      }
      ctx.font = `800 12px ${FONT}`
      ctx.fillStyle = pal[b]
      ctx.textAlign = 'left'
      ctx.textBaseline = 'middle'
      ctx.fillText(b.toUpperCase(), 12, y0)
      if (data.written < 2) return
      ctx.save()
      ctx.beginPath()
      ctx.rect(TRACES_LEFT, li * lh, w - TRACES_LEFT, lh)
      ctx.clip()
      ctx.beginPath()
      const first = Math.floor(head - span)
      const frac = head - Math.floor(head)
      const x0 = TRACES_LEFT
      const xw = w - TRACES_LEFT - 6
      for (let k = 0; k <= span + 1; k++) {
        const idx = first + k
        if (idx < data.written - n || idx < 0) continue
        const v = ring[((idx % n) + n) % n]
        const x = x0 + ((k - frac) / span) * xw
        const y = y0 - (v / this.scale[b]) * (lh / 2 - 6)
        if (k === 0) ctx.moveTo(x, y)
        else ctx.lineTo(x, y)
      }
      ctx.strokeStyle = pal[b]
      ctx.lineWidth = 1.1
      ctx.stroke()
      ctx.restore()
    })
    // Each lane's scale, over its trace on a backing so the trace doesn't run through it.
    ctx.font = `600 10px ${FONT}`
    ctx.textAlign = 'right'
    ctx.textBaseline = 'middle'
    axes.forEach((b, li) => {
      const text = `±${fmtPow(this.scale[b])} mm/s²`
      const tw = ctx.measureText(text).width
      ctx.fillStyle = `rgba(${pal.bg.join(',')},0.82)`
      roundRect(ctx, w - 12 - tw, li * lh + 4, tw + 8, 14, 4)
      ctx.fill()
      ctx.fillStyle = pal.ink3
      ctx.fillText(text, w - 8, li * lh + 11)
    })
  }
}
