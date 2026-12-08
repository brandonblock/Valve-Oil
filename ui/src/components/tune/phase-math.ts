// Parts follow klipper-phase-correction (https://github.com/tetsu97/klipper-phase-correction,
// f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7), Copyright (C) tetsu97, GNU GPLv3. Those parts are the step filter's shift
// (phase_sk.c's ps_shift and stepper.py's speed_params) and the table phases made continuous (profiles.py).
//
// What the Phase correction card computes from a report or the profile to draw it: the step filter's shift (the same
// math as klipper/klippy/chelper/phase_shift.c, checked against rust/vo-services/src/phase_correction/testdata/
// shift_vectors.json), the motor ring, the toolhead trace, the calibration heat map, the verification bars, and the
// vibration landscape. Nothing here touches the DOM.
import type { CalMotor, Comparison, Tables, VerifyMotor } from './phase-correction'

// ---------------------------------------------------------------- the step filter (phase_shift.c)

const PS_LUT_SIZE = 4096
const PS_2PI = 6.283185307179586
let lut: Float32Array | null = null

/** phase_shift.c's sine: a 4096-entry single-precision table, interpolated linearly, as C computes it. */
export function psSin(x: number): number {
  if (!Number.isFinite(x)) return 0
  if (!lut) {
    lut = new Float32Array(PS_LUT_SIZE + 1)
    for (let i = 0; i <= PS_LUT_SIZE; i++) lut[i] = Math.sin((PS_2PI * i) / PS_LUT_SIZE)
  }
  const u = x * (PS_LUT_SIZE / PS_2PI)
  const f = Math.floor(u)
  const i = f - PS_LUT_SIZE * Math.floor(f / PS_LUT_SIZE)
  // C subtracts the two table entries in single precision.
  return lut[i] + (u - f) * Math.fround(lut[i + 1] - lut[i])
}

const smoothstep = (u: number) => (u <= 0 ? 0 : u >= 1 ? 1 : u * u * (3 - 2 * u))

/** One speed table as the filter holds it: speeds (mm/s), magnitudes (mm), phases (rad). */
export type ShiftTable = { v: number[]; mag: number[]; pha: number[] }

/** The filter's state for one motor, as phase_shift_set_params, _set_harmonics and _set_table leave it. */
export type ShiftModel = {
  h: number[]
  origin: number
  angle0: number
  k: number
  vmin: number
  vfull: number
  vfade0: number
  vfade1: number
  vband: number
  /** [direction 0 = −, 1 = +][harmonic slot] */
  t: [ShiftTable[], ShiftTable[]]
}

function lookup(t: ShiftTable, av: number): [number, number] {
  const n = t.v.length
  if (n <= 0) return [0, 0]
  if (n === 1 || av <= t.v[0]) return [t.mag[0], t.pha[0]]
  if (av >= t.v[n - 1]) return [t.mag[n - 1], t.pha[n - 1]]
  let j = 1
  while (j < n - 1 && av > t.v[j]) j++
  const u = (av - t.v[j - 1]) / (t.v[j] - t.v[j - 1])
  return [t.mag[j - 1] + u * (t.mag[j] - t.mag[j - 1]), t.pha[j - 1] + u * (t.pha[j] - t.pha[j - 1])]
}

/** The filter's strength at a motor speed: 0 below vmin, ramping in to vfull, fading out from vfade0 to vfade1. */
export function shiftGain(ps: ShiftModel, av: number): number {
  if (!(av > ps.vmin) || !Number.isFinite(av)) return 0
  if (ps.vfade1 > ps.vfade0 && av >= ps.vfade1) return 0
  let gain = 1
  if (ps.vfull > ps.vmin) gain = smoothstep((av - ps.vmin) / (ps.vfull - ps.vmin))
  if (ps.vfade1 > ps.vfade0) gain *= 1 - smoothstep((av - ps.vfade0) / (ps.vfade1 - ps.vfade0))
  return gain
}

/** The weight of the + direction's tables at a signed speed; the − direction's is 1 minus it. */
export function shiftWeight(ps: ShiftModel, v: number): number {
  let w = v > 0 ? 1 : 0
  if (ps.vband > 0) w = smoothstep((v + ps.vband) / (2 * ps.vband))
  return w
}

/**
 * The shift in mm the filter adds at motor position `pos` (mm, the filter's coordinates) and signed speed `v` (mm/s),
 * ps_shift() line by line. `parts`, when given, receives each harmonic slot's share.
 */
export function psShift(ps: ShiftModel, pos: number, v: number, parts?: number[]): number {
  if (parts) parts.fill(0)
  const av = Math.abs(v)
  if (!(av > ps.vmin) || !Number.isFinite(av)) return 0
  if (ps.vfade1 > ps.vfade0 && av >= ps.vfade1) return 0
  const gain = shiftGain(ps, av)
  if (gain <= 0) return 0
  const w = shiftWeight(ps, v)
  const angle = ps.angle0 + ps.k * (pos - ps.origin)
  let shift = 0
  for (let i = 0; i < ps.h.length; i++) {
    const ha = ps.h[i] * angle
    for (let d = 0; d < 2; d++) {
      const wd = d ? w : 1 - w
      if (wd <= 0) continue
      const [mag, pha] = lookup(ps.t[d][i], av)
      if (mag !== 0) {
        const term = wd * mag * psSin(ha + pha)
        shift += term
        if (parts) parts[i] += gain * term
      }
    }
  }
  return gain * shift
}

/** Python's round(): halves to even. */
const pyRound = (x: number) => {
  const r = Math.round(x)
  return Math.abs(x % 1) === 0.5 && r % 2 ? r - 1 : r
}

/** A table's phases made continuous, so the linear interpolation turns the short way round (upstream `continuous`). */
export function continuousPoints(pts: [number, number, number][]): [number, number, number][] {
  const out: [number, number, number][] = []
  let pp: number | null = null
  for (const [v, mag, p] of pts) {
    let pha = p
    if (pp !== null) pha += 2 * Math.PI * pyRound((pp - pha) / (2 * Math.PI))
    out.push([v, mag, pha])
    pp = pha
  }
  return out
}

/** Upstream's speed_params defaults, in electrical cycles per second (stepper.py F_MIN, F_FULL, F_BAND). */
export const F_MIN = 0.625
export const F_FULL = 3
export const F_BAND = 3

/**
 * The filter's state for a profile's tables, as the Klipper module loads them: magnitudes from rad to mm with |k|,
 * phases continuous, and upstream's default speed parameters (a ramp from 0.625 to 3 electrical cycles a second, the
 * fade from 1.05 to 1.25 times the fastest table speed, and a ±3 cycles a second direction blend). `sign` is the
 * motor's direction sign. The angle is 0 at position 0.
 */
export function shiftModel(tables: Tables, harmonics: number[], periodMm: number, sign = 1): ShiftModel {
  const k = (2 * Math.PI) / periodMm
  const t: [ShiftTable[], ShiftTable[]] = [[], []]
  let vtop = 0
  ;(['neg', 'pos'] as const).forEach((dn, d) => {
    for (const h of harmonics) {
      const pts = continuousPoints(tables[dn][h] ?? [])
      t[d].push({ v: pts.map((p) => p[0]), mag: pts.map((p) => p[1] / k), pha: pts.map((p) => p[2]) })
      for (const p of pts) vtop = Math.max(vtop, p[0])
    }
  })
  return { h: harmonics.slice(), origin: 0, angle0: 0, k: sign * k, vmin: F_MIN * periodMm, vfull: F_FULL * periodMm, vfade0: 1.05 * vtop, vfade1: 1.25 * vtop, vband: F_BAND * periodMm, t }
}

/** The position (mm) at which the filter's angle is `theta`. */
export const positionAt = (ps: ShiftModel, theta: number) => ps.origin + (theta - ps.angle0) / ps.k

/** The shift (µm) and each harmonic's share over one electrical cycle at signed speed v, at `n` angles from 0 to 2π. */
export function shiftCycle(ps: ShiftModel, v: number, n = 256): { theta: number[]; sum: number[]; parts: number[][] } {
  const theta: number[] = []
  const sum: number[] = []
  const parts: number[][] = ps.h.map(() => [])
  const buf = new Array(ps.h.length).fill(0)
  for (let i = 0; i <= n; i++) {
    const th = (2 * Math.PI * i) / n
    theta.push(th)
    sum.push(psShift(ps, positionAt(ps, th), v, buf) * 1000)
    buf.forEach((x, j) => parts[j].push(x * 1000))
  }
  return { theta, sum, parts }
}

/**
 * Step times over one electrical cycle at signed speed v, as commanded and as the filter moves them. Step j is due
 * where the position crosses j step distances; with the filter, where position plus shift does. Times in µs from the
 * cycle's start; `delta` is corrected minus commanded, negative for a step that lands early.
 */
export function stepTimes(ps: ShiftModel, v: number, stepDist: number, periodMm: number): { cmd: number[]; corr: number[]; delta: number[] } {
  const cmd: number[] = []
  const corr: number[] = []
  const delta: number[] = []
  const av = Math.abs(v)
  if (!(av > 0) || !(stepDist > 0)) return { cmd, corr, delta }
  const n = Math.round(periodMm / stepDist)
  const sgn = v > 0 ? 1 : -1
  for (let j = 0; j < n; j++) {
    const x = sgn * j * stepDist
    const t0 = x / v
    let t = t0
    // A fixed point: the shift's slope is below 1 (the profile's monotonic limit), so this converges.
    for (let it = 0; it < 60; it++) {
      const next = (x - psShift(ps, v * t, v)) / v
      if (Math.abs(next - t) < 1e-15) break
      t = next
    }
    cmd.push(t0 * 1e6)
    corr.push(t * 1e6)
    delta.push((t - t0) * 1e6)
  }
  return { cmd, corr, delta }
}

// ---------------------------------------------------------------- shared

/** 1, 2 or 5 times a power of ten, at or above x. */
export function niceUp(x: number): number {
  if (!(x > 0)) return 1
  const p = 10 ** Math.floor(Math.log10(x))
  const n = x / p
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p
}

/** 1, 2 or 5 times a power of ten, at or below x; with `fine`, also 1.5, 3, 4, 6 and 8. */
export function niceDown(x: number, fine = false): number {
  if (!(x > 0)) return 1
  const p = 10 ** Math.floor(Math.log10(x))
  const n = x / p
  const steps = fine ? [8, 6, 5, 4, 3, 2, 1.5, 1] : [5, 2, 1]
  return (steps.find((s) => n >= s) ?? 1) * p
}

/** The index of the value nearest x. */
export function nearestIndex(values: number[], x: number): number {
  let best = 0
  for (let i = 1; i < values.length; i++) if (Math.abs(values[i] - x) < Math.abs(values[best] - x)) best = i
  return best
}

const rms = (v: number[]) => (v.length ? Math.sqrt(v.reduce((s, x) => s + x * x, 0) / v.length) : NaN)

// ---------------------------------------------------------------- calibration charts

export type HeatRow = { h: number; dir: 1 | -1 }
export type HeatCell = { before: number; after: number; ok: boolean; why: string | null } | null
export type CalHeatmap = { rows: HeatRow[]; speeds: number[]; cells: HeatCell[][]; max: number }

/** The calibration heat map: a row per harmonic and direction (H1 +, H1 −, H2 +, ...), a column per speed. */
export function calHeatmap(m: CalMotor, harmonics: number[]): CalHeatmap {
  const hs = harmonics.length ? harmonics : [...new Set(m.points.map((p) => p.h))].sort((a, b) => a - b)
  const rows: HeatRow[] = hs.flatMap((h) => [
    { h, dir: 1 as const },
    { h, dir: -1 as const },
  ])
  const speeds = m.speeds
  let max = 0
  const cells = rows.map((r) =>
    speeds.map((s) => {
      const p = m.points.find((q) => q.h === r.h && q.dir === r.dir && q.speed === s)
      if (!p) return null
      max = Math.max(max, p.beforeUm, p.afterUm)
      return { before: p.beforeUm, after: p.afterUm, ok: p.ok, why: p.why }
    }),
  )
  return { rows, speeds, cells, max }
}

/** Each harmonic's vibration by speed before and after, the RMS over both directions (NaN where unmeasured). */
export function calHarmonicCurves(m: CalMotor, harmonics: number[]): { h: number; before: number[]; after: number[] }[] {
  return harmonics.map((h) => {
    const at = (s: number, key: 'beforeUm' | 'afterUm') => rms(m.points.filter((p) => p.h === h && p.speed === s).map((p) => p[key]))
    return { h, before: m.speeds.map((s) => at(s, 'beforeUm')), after: m.speeds.map((s) => at(s, 'afterUm')) }
  })
}

/** The stored correction's size per harmonic and direction by speed, in µm of motor travel (mag / k). */
export function tableCurves(tables: Tables, harmonics: number[], periodMm: number): { h: number; dir: 1 | -1; speeds: number[]; um: number[] }[] {
  const k = (2 * Math.PI) / periodMm
  return harmonics.flatMap((h) =>
    (['pos', 'neg'] as const).map((d) => {
      const pts = tables[d][h] ?? []
      return { h, dir: d === 'pos' ? (1 as const) : (-1 as const), speeds: pts.map((p) => p[0]), um: pts.map((p) => (p[1] / k) * 1000) }
    }),
  )
}

// ---------------------------------------------------------------- hero: ring, trace, headline

/** The speed whose uncorrected vibration is largest, where the hero row looks. */
export function worstSpeed(m: CalMotor | VerifyMotor): number | null {
  if ('points' in m) {
    let best: number | null = null
    let top = -1
    for (const c of m.curve) if (c.offUm > top) (top = c.offUm), (best = c.speed)
    return best ?? m.speeds[0] ?? null
  }
  let best: number | null = null
  let top = -1
  for (const c of m.harmonic?.cells ?? []) if (Number.isFinite(c.offUm) && c.offUm > top) (top = c.offUm), (best = c.speed)
  return best ?? m.speeds[0] ?? null
}

/** Each harmonic's after-to-before ratio of vibration at a speed (nearest measured), both directions together. */
export function residualRatios(m: CalMotor | VerifyMotor, speed: number, harmonics: number[]): Record<number, number> {
  const out: Record<number, number> = {}
  if ('points' in m) {
    const s = m.speeds[nearestIndex(m.speeds, speed)]
    for (const h of harmonics) {
      const pts = m.points.filter((p) => p.h === h && p.speed === s)
      const b = rms(pts.map((p) => p.beforeUm))
      const a = rms(pts.map((p) => p.afterUm))
      out[h] = b > 0 && Number.isFinite(a) ? a / b : 1
    }
  } else if (m.perHarmonic) {
    const i = nearestIndex(m.perHarmonic.speeds, speed)
    for (const h of harmonics) {
      const b = m.perHarmonic.off[h]?.[i]
      const a = m.perHarmonic.on[h]?.[i]
      out[h] = b != null && a != null && b > 0 && Number.isFinite(a) ? a / b : 1
    }
  }
  return out
}

export type Ring = {
  /** Angles 0..2π, closed. */
  theta: number[]
  /** The estimated position error over the cycle, without and with the correction, in µm. */
  before: number[]
  after: number[]
  /** The ring's true-scale radius in µm: one electrical cycle's travel as its circumference. */
  radiusUm: number
  /** How much larger than true scale the error is drawn. */
  factor: number
  speed: number
}

/**
 * The motor ring: one electrical cycle as a circle whose radius carries the estimated position error, the correction
 * negated (upstream's "estimated actual"), at a speed in direction +. After the correction each harmonic keeps the
 * share the measurement left of it. The error is drawn `factor` times larger than true scale, so the before ring's
 * peak-to-peak is about `spread` of the radius, whatever the report.
 */
export function motorRing(model: ShiftModel, ratios: Record<number, number>, speed: number, periodMm: number, n = 256, spread = 0.28): Ring {
  const cyc = shiftCycle(model, speed, n)
  const before = cyc.sum.map((s) => -s)
  const after = cyc.theta.map((_, i) => -model.h.reduce((acc, h, j) => acc + cyc.parts[j][i] * (ratios[h] ?? 1), 0))
  const radiusUm = (periodMm * 1000) / (2 * Math.PI)
  // Two significant figures keep the stated factor readable and the ripple within a few percent of the aim.
  const pp = Math.max(1e-9, Math.max(...before) - Math.min(...before))
  const factor = Number(((spread * radiusUm) / pp).toPrecision(2))
  return { theta: cyc.theta, before, after, radiusUm, factor, speed }
}

/** Points of a ring path, blended from before (t = 0) to after (t = 1), for a circle of radius r (px). */
export function ringPoints(ring: Ring, t: number, r: number, cx: number, cy: number): [number, number][] {
  const scale = (r / ring.radiusUm) * ring.factor
  return ring.theta.map((th, i) => {
    const e = ring.before[i] + (ring.after[i] - ring.before[i]) * t
    const rr = r + e * scale
    // Angle 0 at the top, turning clockwise, as a dial reads.
    return [cx + rr * Math.sin(th), cy - rr * Math.cos(th)]
  })
}

/** How far a ring is from a true circle: the largest radial error over the smallest, as a fraction of the radius. */
export const ringRoughness = (errors: number[], radiusUm: number) => (Math.max(...errors) - Math.min(...errors)) / radiusUm

/** The toolhead's displacement (µm) along its motor's direction from harmonic phasors, over `cycles` electrical cycles. */
export function toolheadTrace(phasors: { h: number; p: [number, number] }[], cycles = 3, perCycle = 120): number[] {
  const n = cycles * perCycle
  const out: number[] = []
  for (let i = 0; i <= n; i++) {
    const th = (2 * Math.PI * i) / perCycle
    let y = 0
    for (const { h, p } of phasors) y += p[0] * Math.cos(h * th) - p[1] * Math.sin(h * th)
    out.push(y)
  }
  return out
}

/** The phasors the trace is built from at a speed: off and on (verification) or before and after (calibration), direction +. */
export function tracePhasors(m: CalMotor | VerifyMotor, speed: number): { off: { h: number; p: [number, number] }[]; on: { h: number; p: [number, number] }[] } {
  const off: { h: number; p: [number, number] }[] = []
  const on: { h: number; p: [number, number] }[] = []
  if ('points' in m) {
    for (const p of m.points) {
      if (p.speed !== speed || p.dir !== 1) continue
      if (p.before) off.push({ h: p.h, p: p.before })
      if (p.after) on.push({ h: p.h, p: p.after })
    }
  } else {
    const speeds = [...new Set(m.phasors.map((p) => p.speed))]
    const s = speeds.length ? speeds[nearestIndex(speeds, speed)] : speed
    for (const p of m.phasors) {
      if (p.speed !== s) continue
      if (p.off) off.push({ h: p.h, p: p.off })
      if (p.on) on.push({ h: p.h, p: p.on })
    }
  }
  return { off, on }
}

export type Headline = { change: number; ci: [number, number] | null; worst: { speed: number; change: number } | null; offUm: number; onUm: number; band: number | null }

/** The hero number: vibration removed (verification) or expected (calibration), its interval and the weakest speed. */
export function headline(m: CalMotor | VerifyMotor): Headline | null {
  if ('points' in m) {
    const s = m.summary
    return s ? { change: s.change, ci: null, worst: s.worst ? { speed: s.worst.speed, change: s.worst.change } : null, offUm: s.offUm, onUm: s.onUm, band: null } : null
  }
  const tot = m.harmonic?.total
  if (!tot) return null
  const w = m.harmonic?.worst
  return { change: tot.change, ci: tot.ci, worst: w ? { speed: w.speed, change: w.change } : null, offUm: tot.offUm, onUm: tot.onUm, band: m.band?.total?.change ?? null }
}

/** The headline's value t of the way through its count-up, eased out. */
export const countUp = (target: number, t: number) => target * (1 - (1 - Math.min(1, Math.max(0, t))) ** 3)

// ---------------------------------------------------------------- verification charts

/** True when a 95 % interval includes zero, so the direction of the change isn't certain and its bar is faded. */
export const ciCrossesZero = (ci: [number, number] | null) => !ci || (ci[0] <= 0 && ci[1] >= 0)

export type ChangeBar = { speed: number; change: number | null; ci: [number, number] | null; faded: boolean }

/** The change bars of a comparison, per speed of the motor, in percent. */
export function changeBars(c: Comparison | null, speeds: number[]): ChangeBar[] {
  return speeds.map((s) => {
    const cell = c?.cells.find((x) => x.speed === s)
    const ci = cell?.ci ? ([cell.ci[0] * 100, cell.ci[1] * 100] as [number, number]) : null
    return { speed: s, change: cell?.change != null ? cell.change * 100 : null, ci, faded: cell?.change == null || ciCrossesZero(ci) }
  })
}

/** The geometric centre of each log-spaced bin. */
export const binCenters = (edges: number[]) => edges.slice(0, -1).map((e, i) => Math.sqrt(e * edges[i + 1]))

/** The bin a frequency falls in, or -1 outside the edges. */
export function binOf(edges: number[], f: number): number {
  if (!(f >= edges[0]) || !(f < edges[edges.length - 1])) return -1
  let lo = 0
  let hi = edges.length - 1
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1
    if (edges[mid] <= f) lo = mid
    else hi = mid
  }
  return lo
}

/**
 * A spectrum row with its empty bins (no FFT line in them, at the low end) filled from the nearest bin with a value, so
 * a surface has no holes. All-empty rows stay NaN.
 */
export function fillGaps(row: number[]): number[] {
  const out = row.slice()
  const have = out.map((v, i) => (Number.isFinite(v) && v > 0 ? i : -1)).filter((i) => i >= 0)
  if (!have.length) return out.map(() => NaN)
  for (let i = 0; i < out.length; i++) {
    if (Number.isFinite(out[i]) && out[i] > 0) continue
    let best = have[0]
    for (const j of have) if (Math.abs(j - i) < Math.abs(best - i)) best = j
    out[i] = out[best]
  }
  return out
}

export type Landscape = {
  /** Bin centres (Hz) and speeds (mm/s), the grid's axes. */
  freqs: number[]
  speeds: number[]
  /** Displacement in dB re 1 µm, [speed][bin], gaps filled. */
  off: number[][]
  on: number[][]
  /** The floor and top of both, for a shared height axis. */
  lo: number
  hi: number
  /** The change in dB per cell, on against off; NaN where off is too small to read or a bin had no line. */
  change: number[][]
}

const db = (um: number) => 20 * Math.log10(um)

/**
 * The vibration landscape: displacement over speed × frequency, off and on, in dB re 1 µm. Heights are clamped to 48 dB
 * below the top, so the broadband floor lies flat and the motor harmonics' ridges stand clear of it. A change cell is
 * left out where the off arm is more than 40 dB below the top (blank is tiny), as upstream's map does.
 */
export function landscape(sp: NonNullable<VerifyMotor['spectra']>, range = 48): Landscape | null {
  const n = sp.speeds.length
  if (!n || sp.off.length !== n || sp.on.length !== n || sp.edges.length < 3) return null
  // Bins no row has a line in, at either end (below the lowest FFT line, above the accelerometer's band), are left out.
  const has = (j: number) => sp.off.some((r) => r[j] > 0) || sp.on.some((r) => r[j] > 0)
  let j0 = 0
  let j1 = sp.edges.length - 2
  while (j0 < j1 && !has(j0)) j0++
  while (j1 > j0 && !has(j1)) j1--
  if (j1 - j0 < 1) return null
  const freqs = binCenters(sp.edges).slice(j0, j1 + 1)
  const cut = (m: number[][]) => m.map((row) => row.slice(j0, j1 + 1))
  const offUm = cut(sp.off)
  const onUm = cut(sp.on)
  const toDb = (m: number[][]) => m.map((row) => fillGaps(row).map((v) => (Number.isFinite(v) ? db(v) : NaN)))
  const off = toDb(offUm)
  const on = toDb(onUm)
  let hi = -Infinity
  for (const m of [off, on]) for (const row of m) for (const v of row) if (Number.isFinite(v) && v > hi) hi = v
  if (!Number.isFinite(hi)) return null
  const lo = hi - range
  const clamp = (m: number[][]) => m.map((row) => row.map((v) => (Number.isFinite(v) ? Math.max(lo, v) : lo)))
  const change = offUm.map((row, i) =>
    row.map((o, j) => {
      const a = onUm[i]?.[j]
      if (!(o > 0) || !(a != null && a > 0) || db(o) < hi - 40) return NaN
      return db(a) - db(o)
    }),
  )
  return { freqs, speeds: sp.speeds.slice(), off: clamp(off), on: clamp(on), lo, hi, change }
}

/** Heights blended from off (t = 0) to on (t = 1), for the landscape's switch. */
export const blendGrid = (a: number[][], b: number[][], t: number) => (t <= 0 ? a : t >= 1 ? b : a.map((row, i) => row.map((v, j) => v + (b[i][j] - v) * t)))

/** The motor harmonics' frequency at a speed: h × speed / period. */
export const harmonicHz = (h: number, speed: number, periodMm: number) => (h * speed) / periodMm
