// The scope's scales and labels, kept apart from the canvas so they can be tested.

/** A power as the axis writes it: 1M, 100k, 10, 0.1. */
export function fmtPow(v: number): string {
  if (!Number.isFinite(v) || v <= 0) return '0'
  const units: [number, string][] = [
    [1e9, 'G'],
    [1e6, 'M'],
    [1e3, 'k'],
  ]
  for (const [d, s] of units) if (v >= d) return (v / d).toFixed(v / d >= 10 ? 0 : 1).replace(/\.0$/, '') + s
  if (v >= 1) return v.toFixed(0)
  return String(Number(v.toPrecision(1)))
}

/**
 * Frequency ticks across [fmin, fmax]: every 10, 20, 25, 50 or 100 Hz, the finest that leaves `minGap` pixels between
 * labels over `width` pixels (by default, 20 Hz over a range wider than 150 Hz and 50 over 300, as the mockup).
 */
export function freqTicks(fmin: number, fmax: number, width?: number, minGap = 36): number[] {
  const span = fmax - fmin
  let step = span > 300 ? 50 : span > 150 ? 20 : 10
  if (width && width > 0) step = [10, 20, 25, 50, 100, 200].find((s) => s >= step && (width * s) / span >= minGap) ?? 200
  const out: number[] = []
  for (let f = Math.ceil(fmin / step) * step; f <= fmax + 1e-9; f += step) out.push(Math.round(f * 1000) / 1000)
  return out
}

/** Whole decades between two log10 values, for the power axis's lines. */
export function decadeTicks(lo: number, hi: number): number[] {
  const out: number[] = []
  for (let d = Math.ceil(lo - 1e-9); d <= Math.floor(hi + 1e-9); d++) out.push(d + 0)
  return out
}

export type LinearScale = (v: number) => number

/** Maps [d0, d1] onto [r0, r1]. */
export const linear =
  (d0: number, d1: number, r0: number, r1: number): LinearScale =>
  (v) =>
    r0 + ((v - d0) / (d1 - d0 || 1)) * (r1 - r0)

/** The median of a stretch of values, ignoring ones that aren't finite. */
export function median(values: ArrayLike<number>, from = 0, to = values.length): number {
  const s: number[] = []
  for (let i = Math.max(0, from); i < Math.min(values.length, to); i++) if (Number.isFinite(values[i])) s.push(values[i])
  if (!s.length) return NaN
  s.sort((a, b) => a - b)
  return s[s.length >> 1]
}

/**
 * The power axis's range in log10, from the spectrum's noise floor (its median) and its highest point: the floor
 * sits a decade above the bottom, and the top eases down slowly after a peak so the axis doesn't jump.
 */
export class PowerRange {
  lo = NaN
  hi = 5
  private floor = NaN
  private top = -Infinity

  /** `floor` and `peak` are log10 of power; dt in seconds. */
  update(floor: number, peak: number, dt: number) {
    if (Number.isFinite(floor)) this.floor = Number.isFinite(this.floor) ? this.floor + (floor - this.floor) * Math.min(1, dt / 3) : floor
    const f = Number.isFinite(this.floor) ? this.floor : 0
    // The whole decade half a decade or more under the floor; a floor that rises by less than a decade keeps it.
    const lo = Math.floor(f - 0.5)
    if (!Number.isFinite(this.lo) || lo < this.lo || lo > this.lo + 1) this.lo = lo
    // Room above the highest point, as the mockup's top × 6, falling back by 3% a frame at 60 Hz.
    const want = Number.isFinite(peak) ? peak + Math.log10(6) : this.lo + 4
    this.top = Math.max(want, this.top + Math.log10(0.97) * dt * 60)
    this.hi = Math.max(this.lo + 4, this.top)
  }
}

/** The waterfall's colour window in log10: from just under the floor to the strongest level seen lately. */
export class LevelWindow {
  lo = 0
  hi = 5
  private floor = NaN
  private top = -Infinity

  update(floor: number, peak: number, dt: number) {
    if (Number.isFinite(floor)) this.floor = Number.isFinite(this.floor) ? this.floor + (floor - this.floor) * Math.min(1, dt / 4) : floor
    if (Number.isFinite(peak)) this.top = Math.max(peak, Number.isFinite(this.top) ? this.top - dt * 0.05 : peak)
    const f = Number.isFinite(this.floor) ? this.floor : 0
    this.lo = f - 0.3
    this.hi = Math.max(this.lo + 3.5, Number.isFinite(this.top) ? this.top : this.lo + 5)
  }
}

export type PeakLabel = { x: number; y: number; width: number; text: string; dotY: number }

/**
 * Places peak labels over their peaks: each pill sits 16 px above its peak, no higher than the plot's top, and a
 * pill that would overlap one already placed moves above it (or below, at the top).
 */
export function placePeakLabels(
  peaks: { x: number; y: number; text: string }[],
  measure: (text: string) => number,
  top: number,
  bottom: number,
  height = 18,
): PeakLabel[] {
  const placed: PeakLabel[] = []
  const order = peaks.map((p, i) => ({ p, i })).sort((a, b) => a.p.y - b.p.y)
  const out: PeakLabel[] = new Array(peaks.length)
  for (const { p, i } of order) {
    const width = measure(p.text) + 14
    let y = Math.max(top + height / 2, Math.min(bottom - height / 2, p.y - 16))
    const overlaps = (yy: number) => placed.some((q) => Math.abs(q.x - p.x) < (q.width + width) / 2 + 4 && Math.abs(q.y - yy) < height + 2)
    for (let tries = 0; tries < 6 && overlaps(y); tries++) {
      const hit = placed.find((q) => Math.abs(q.x - p.x) < (q.width + width) / 2 + 4 && Math.abs(q.y - y) < height + 2)!
      const up = hit.y - height - 3
      y = up >= top + height / 2 ? up : hit.y + height + 3
    }
    const label = { x: p.x, y, width, text: p.text, dotY: p.y }
    placed.push(label)
    out[i] = label
  }
  return out
}

/** A peak's label: its frequency to 0.1 Hz. */
export const peakText = (freq: number) => `${freq.toFixed(1)} Hz`

/** For each pixel column, the fractional bin it reads, so the waterfall can blend neighbouring bins. */
export function columnBins(columns: number, fmin: number, fmax: number, binWidth: number, bins: number): Float32Array {
  const out = new Float32Array(columns)
  for (let x = 0; x < columns; x++) {
    const f = fmin + ((x + 0.5) / columns) * (fmax - fmin)
    out[x] = Math.max(0, Math.min(bins - 1, f / binWidth))
  }
  return out
}

/** Where a level meter's bar reaches, in percent, on a log scale from 10 mm/s² to 20,000 mm/s². */
export const meterPercent = (v: number) => Math.max(0, Math.min(100, ((Math.log10(Math.max(v, 10)) - 1) / (Math.log10(20000) - 1)) * 100))

/** The side the big readout sits on: whichever third of the plot is quieter, keeping its side unless clearly louder. */
export function quieterSide(shown: ArrayLike<number>, i0: number, i1: number, current: 'left' | 'right'): 'left' | 'right' {
  const third = Math.max(1, Math.floor((i1 - i0) / 3))
  const mean = (a: number, b: number) => {
    let s = 0
    let n = 0
    for (let i = a; i < b; i++) if (Number.isFinite(shown[i])) (s += shown[i]), n++
    return n ? s / n : 0
  }
  const left = mean(i0, i0 + third)
  const right = mean(i1 - third, i1)
  if (current === 'right' && right > left + 0.6) return 'left'
  if (current === 'left' && left > right + 0.6) return 'right'
  return current
}
