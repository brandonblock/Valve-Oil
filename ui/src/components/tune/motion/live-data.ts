// What Motion's scope draws, kept from the live frames outside React: the newest spectrum eased towards on every
// animation frame, the waterfall's rows, the traces' last seconds, the axis levels, peak hold, and the response a
// running test has drawn so far (design.md "Drawing a running test").
import { levelLog, TRACE_SCALE, type SpectrumFrame, type TracesFrame } from './live-protocol'

export const TRACE_SECONDS = 2.5
/** Waterfall rows kept: 20 s of 10 spectra a second. */
export const WATERFALL_ROWS = 200
/** The level meters' window, in seconds. */
const RMS_SECONDS = 0.4
/** How fast the drawn spectrum follows a new frame, in seconds. */
const EASE_SECONDS = 0.07
/** A running test's response keeps the largest power within this of the excitation frequency. */
export const RESPONSE_HALF_WIDTH = 1.5

export type Plane = 'x' | 'y' | 'z' | 'sum'
export const PLANES: readonly Plane[] = ['x', 'y', 'z', 'sum']

export type Response = {
  /** The measurement it belongs to: a new one starts a new curve. */
  key: string
  plane: Plane
  /** Linear power per bin, the largest seen near the excitation. */
  power: Float32Array
  seen: Uint8Array
  /** The newest excitation frequency. */
  freq: number
  /** A test's sweep, which only rises; a hold goes either way. */
  sweep: boolean
}

/** The plane a test's measurement reads: X or Y for an axis, the sum for a belt or anything else. */
export function responsePlane(phase: string, holdAxis: 'x' | 'y' | null): Plane {
  const p = phase.trim().toLowerCase().replace(/^hold_/, '')
  if (p === 'x' || p === 'y' || p === 'z') return p
  if (!p && holdAxis) return holdAxis
  return 'sum'
}

export class LiveData {
  spectrum: SpectrumFrame | null = null
  /** Spectrum frames taken, which renderers compare to see a new one. */
  version = 0
  /** The drawn spectrum, log10 of power, easing towards the newest frame. */
  shown: Record<Plane, Float32Array> = { x: new Float32Array(0), y: new Float32Array(0), z: new Float32Array(0), sum: new Float32Array(0) }
  /** The highest of the sum's levels since peak hold was reset, as log10 of power. */
  hold: Float32Array = new Float32Array(0)
  /** The waterfall's rows (the sum's levels), oldest overwritten first; `rowCount` counts every row taken. */
  rows: (Uint16Array | null)[] = new Array(WATERFALL_ROWS).fill(null)
  rowCount = 0
  /** Each axis's last seconds in mm/s², a ring written at `written`. */
  traces: Record<'x' | 'y' | 'z', Float32Array> = { x: new Float32Array(1000), y: new Float32Array(1000), z: new Float32Array(1000) }
  traceRate = 400
  written = 0
  /** When the newest traces arrived (performance.now ms), so the traces scroll smoothly between frames. */
  tracesAt = 0
  rms = { x: 0, y: 0, z: 0 }
  rmsPeak = { x: 0, y: 0, z: 0 }
  response: Response | null = null
  /** The axis a hold shakes, for its response; set by the panel. */
  holdAxis: 'x' | 'y' | null = null
  /** Builds a response while a frame's frequency is set; the panel turns it on for a running test or hold. */
  trackResponse = false
  /** Frozen: frames are still taken, the drawing stays as it is. */
  frozen = false
  private target: Record<Plane, Float32Array> = { x: new Float32Array(0), y: new Float32Array(0), z: new Float32Array(0), sum: new Float32Array(0) }
  private lastTick = 0

  get bins() {
    return this.spectrum?.sum.length ?? 0
  }

  get binWidth() {
    return this.spectrum?.binWidth || 0.78125
  }

  pushSpectrum(f: SpectrumFrame) {
    const n = f.sum.length
    const fresh = this.shown.sum.length !== n
    for (const p of PLANES) {
      if (fresh) {
        this.shown[p] = new Float32Array(n)
        this.target[p] = new Float32Array(n)
      }
      const src = f[p]
      const t = this.target[p]
      for (let i = 0; i < n; i++) t[i] = levelLog(src[i])
      if (fresh) this.shown[p].set(t)
    }
    if (this.hold.length !== n) this.hold = new Float32Array(n).fill(-Infinity)
    const sum = this.target.sum
    for (let i = 0; i < n; i++) if (sum[i] > this.hold[i]) this.hold[i] = sum[i]
    this.spectrum = f
    this.version++
    this.rows[this.rowCount % WATERFALL_ROWS] = f.sum
    this.rowCount++
    if (this.trackResponse && f.freq != null) this.addResponse(f)
  }

  private addResponse(f: SpectrumFrame) {
    const plane = responsePlane(f.phase, this.holdAxis)
    const key = `${f.phase}|${plane}`
    const n = f.sum.length
    if (!this.response || this.response.key !== key || this.response.power.length !== n) {
      this.response = { key, plane, power: new Float32Array(n), seen: new Uint8Array(n), freq: f.freq!, sweep: !this.holdAxis && !/^hold/i.test(f.phase) }
    }
    const r = this.response
    r.freq = f.freq!
    const w = f.binWidth || 0.78125
    const lo = Math.max(0, Math.floor((f.freq! - RESPONSE_HALF_WIDTH) / w))
    const hi = Math.min(n - 1, Math.ceil((f.freq! + RESPONSE_HALF_WIDTH) / w))
    const src = f[plane]
    for (let i = lo; i <= hi; i++) {
      const p = src[i] ? 10 ** levelLog(src[i]) : 0
      if (p > r.power[i]) r.power[i] = p
      r.seen[i] = 1
    }
  }

  pushTraces(f: TracesFrame, now: number) {
    if (f.rate > 0 && Math.round(f.rate) !== this.traceRate) {
      this.traceRate = Math.round(f.rate)
      const n = Math.max(1, Math.round(this.traceRate * TRACE_SECONDS))
      this.traces = { x: new Float32Array(n), y: new Float32Array(n), z: new Float32Array(n) }
      this.written = 0
    }
    const k = f.x.length
    for (const a of ['x', 'y', 'z'] as const) {
      const ring = this.traces[a]
      const src = f[a]
      const n = ring.length
      for (let i = 0; i < k; i++) ring[(this.written + i) % n] = src[i] * TRACE_SCALE
    }
    this.written += k
    this.tracesAt = now
    const win = Math.min(this.traces.x.length, Math.round(RMS_SECONDS * this.traceRate), this.written)
    for (const a of ['x', 'y', 'z'] as const) {
      const ring = this.traces[a]
      const n = ring.length
      let s = 0
      for (let i = 1; i <= win; i++) {
        const v = ring[(this.written - i + n * 2) % n]
        s += v * v
      }
      this.rms[a] = win ? Math.sqrt(s / win) : 0
      this.rmsPeak[a] = Math.max(this.rms[a], this.rmsPeak[a] * 0.94)
    }
  }

  /** Eases the drawn spectrum towards the newest frame; call once per animation frame. */
  tick(now: number) {
    const dt = this.lastTick ? Math.min(0.25, (now - this.lastTick) / 1000) : 1
    this.lastTick = now
    if (this.frozen) return
    const k = 1 - Math.exp(-dt / EASE_SECONDS)
    for (const p of PLANES) {
      const s = this.shown[p]
      const t = this.target[p]
      for (let i = 0; i < s.length; i++) s[i] += (t[i] - s[i]) * k
    }
  }

  /** The stream stopped: the levels fall to nothing rather than stay at their last reading. */
  quiet() {
    for (const a of ['x', 'y', 'z'] as const) this.rms[a] = this.rmsPeak[a] = 0
  }

  resetHold() {
    this.hold.fill(-Infinity)
  }

  clearResponse() {
    this.response = null
  }

  /** Forgets everything, as after a reconnect to a different stream. */
  reset() {
    this.spectrum = null
    this.rows.fill(null)
    this.rowCount = 0
    this.written = 0
    this.response = null
    for (const a of ['x', 'y', 'z'] as const) {
      this.traces[a].fill(0)
      this.rms[a] = this.rmsPeak[a] = 0
    }
  }
}
