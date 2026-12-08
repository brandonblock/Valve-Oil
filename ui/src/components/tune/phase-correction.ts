// Valve Oil's phase correction (vo_phase_correction): its commands, its status, its progress file, and its reports and
// profile read into what the Calibrate tab's Phase correction card draws.
//
// The files are in the config root's vo_phase_correction/ folder, written by `vo-services phase-correction`
// (rust/vo-services/src/phase_correction/README.md has every field): profile.json, profile.prev.json, progress.json,
// calibration-<session>.json and verify-<session>.json. Everything here reads missing or misshapen fields as absent, so
// a field named differently costs a chart, not the card.
import { gcode } from '../control/gcode'

export const PHASE_ROOT = 'config'
export const PHASE_FOLDER = 'vo_phase_correction'
export const PROFILE_PATH = `${PHASE_FOLDER}/profile.json`
export const PROGRESS_PATH = `${PHASE_FOLDER}/progress.json`

// ---------------------------------------------------------------- reading helpers

type Json = unknown
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Obj = Record<string, any>

const isObj = (v: Json): v is Obj => !!v && typeof v === 'object' && !Array.isArray(v)
const num = (v: Json): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const str = (v: Json): string | null => (typeof v === 'string' && v ? v : null)
const strings = (v: Json): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [])
/** Numbers, NaN where an entry isn't one (null in the report). */
const nums = (v: Json): number[] => (Array.isArray(v) ? v.map((x) => (typeof x === 'number' && Number.isFinite(x) ? x : NaN)) : [])
const pair = (v: Json): [number, number] | null => (Array.isArray(v) && v.length === 2 && num(v[0]) != null && num(v[1]) != null ? [v[0], v[1]] : null)
const dirOf = (v: Json): 1 | -1 | null => (v === 1 ? 1 : v === -1 ? -1 : null)

// ---------------------------------------------------------------- status

export type MotorWhy = 'not calibrated' | 'setup changed' | 'no angle' | 'steps lost' | 'off'
export type MotorState = { name: string; corrected: boolean; why: string | null }

export type PhaseStatus = {
  /** False when the object is missing, as on a Klipper without the module. */
  present: boolean
  available: boolean
  reason: string | null
  enabled: boolean
  phase: 'moving' | 'analyzing' | null
  active: boolean
  progress: { done: number; total: number } | null
  message: string
  motors: MotorState[]
  /** Relative to the config root, such as vo_phase_correction/calibration-20261208-011209.json */
  lastReport: string | null
  lastError: string | null
}

/** A report path from the status, which may be the printer's absolute path, as one relative to the config root. */
export function reportPath(v: string | null): string | null {
  if (!v) return null
  const name = v.split('/').pop() ?? ''
  return /^(calibration|verify)-.+\.json$/.test(name) ? `${PHASE_FOLDER}/${name}` : null
}

export function phaseStatus(raw: Obj | undefined): PhaseStatus {
  const present = !!raw && Object.keys(raw).length > 0
  const phase = raw?.phase === 'moving' || raw?.phase === 'analyzing' ? raw.phase : null
  const p = raw?.progress
  const done = num(p?.done)
  const total = num(p?.total)
  const motors: MotorState[] = isObj(raw?.motors)
    ? Object.entries(raw.motors as Obj).map(([name, m]) => ({ name, corrected: !!m?.corrected, why: str(m?.why) }))
    : []
  motors.sort((a, b) => a.name.localeCompare(b.name))
  return {
    present,
    available: !!raw?.available,
    reason: str(raw?.reason),
    enabled: !!raw?.enabled,
    phase,
    active: phase != null || !!raw?.active,
    progress: done != null && total != null && total > 0 ? { done, total } : null,
    message: typeof raw?.message === 'string' ? raw.message : '',
    motors,
    lastReport: reportPath(str(raw?.last_report)),
    lastError: str(raw?.last_error),
  }
}

// ---------------------------------------------------------------- commands

export const PHASE_COMMANDS = {
  calibrate: 'VO_PHASE_CORRECTION_CALIBRATE',
  verify: 'VO_PHASE_CORRECTION_VERIFY',
  enable: 'VO_PHASE_CORRECTION_ENABLE',
  disable: 'VO_PHASE_CORRECTION_DISABLE',
  restore: 'VO_PHASE_CORRECTION_RESTORE',
} as const

/**
 * Klipper's webhook that stops a measurement after its current run. A running session holds the G-code mutex, so
 * VO_PHASE_CORRECTION_STOP would wait for it to end; the webhook doesn't.
 */
export const STOP_METHOD = 'printer.vo_phase_correction.stop'

export const calibrateCommand = (o: { stepper?: string | null; maxSpeed?: number | null } = {}) =>
  `${PHASE_COMMANDS.calibrate}${o.stepper ? ` STEPPER=${o.stepper}` : ''}${o.maxSpeed != null && Number.isFinite(o.maxSpeed) ? gcode` MAX_SPEED=${o.maxSpeed}` : ''}`

export const verifyCommand = (o: { stepper?: string | null; repeats?: number | null } = {}) =>
  `${PHASE_COMMANDS.verify}${o.stepper ? ` STEPPER=${o.stepper}` : ''}${o.repeats != null && Number.isFinite(o.repeats) ? gcode` REPEATS=${Math.round(o.repeats)}` : ''}`

// ---------------------------------------------------------------- progress.json

export type ProgressPoint = { motor: string; speed: number; dir: 1 | -1; harmonic: number; beforeUm: number; afterUm: number; ok: boolean }
export type ProgressRun = { motor: string; speed: number; dir: 1 | -1; arm: string; repeat: number; harmonicUm: number; bandUm: number }
export type Progress = {
  session: string
  mode: 'calibrate' | 'verify'
  done: number
  total: number
  current: { motor: string; speed: number; dir: 1 | -1; kind: string; arm: string | null } | null
  points: ProgressPoint[]
  runs: ProgressRun[]
}

export function parseProgress(raw: Json): Progress | null {
  if (!isObj(raw) || raw.format !== 'vo-phase-correction-progress') return null
  const mode = raw.mode === 'verify' ? 'verify' : 'calibrate'
  const c = raw.current
  const points: ProgressPoint[] = Array.isArray(raw.points)
    ? raw.points.flatMap((p: Obj) => {
        const speed = num(p?.speed)
        const dir = dirOf(p?.dir)
        const h = num(p?.harmonic ?? p?.h)
        const b = num(p?.before_um)
        const a = num(p?.after_um)
        return str(p?.motor) && speed != null && dir && h != null && b != null && a != null ? [{ motor: p.motor, speed, dir, harmonic: h, beforeUm: b, afterUm: a, ok: !!p.ok }] : []
      })
    : []
  const runs: ProgressRun[] = Array.isArray(raw.runs)
    ? raw.runs.flatMap((r: Obj) => {
        const speed = num(r?.speed)
        const dir = dirOf(r?.dir)
        return str(r?.motor) && speed != null && dir && str(r?.arm)
          ? [{ motor: r.motor, speed, dir, arm: r.arm, repeat: num(r.repeat) ?? 0, harmonicUm: num(r.harmonic_um) ?? NaN, bandUm: num(r.band_um) ?? NaN }]
          : []
      })
    : []
  return {
    session: str(raw.session) ?? '',
    mode,
    done: num(raw.done) ?? 0,
    total: num(raw.total) ?? 0,
    current:
      isObj(c) && str(c.motor) && num(c.speed) != null && dirOf(c.dir)
        ? { motor: c.motor, speed: c.speed, dir: dirOf(c.dir)!, kind: str(c.kind) ?? '', arm: str(c.arm) }
        : null,
    points,
    runs,
  }
}

/** A cell of the live grid: a speed in one direction and one harmonic (calibration), or one arm (verification). */
export type GridCell = { row: string; speed: number; before: number | null; after: number | null; ok: boolean; count: number }
export type ProgressGrid = { motor: string; speeds: number[]; rows: string[]; cells: Map<string, GridCell>; current: { dir: '+' | '-'; speed: number } | null }

export const gridKey = (row: string, speed: number) => `${row}@${speed}`

/**
 * The live grid of a session's progress per motor. Calibration rows are harmonic and direction (H1 +, H1 −, ...), each
 * cell the point's before and after. Verification rows are the directions, each cell the mean off and on vibration of
 * the motor harmonics over the runs so far.
 */
export function progressGrids(p: Progress, harmonics: number[] = []): ProgressGrid[] {
  const motors: string[] = []
  const add = (m: string) => !motors.includes(m) && motors.push(m)
  for (const x of p.points) add(x.motor)
  for (const x of p.runs) add(x.motor)
  if (p.current) add(p.current.motor)
  return motors.map((motor) => {
    const speeds = new Set<number>()
    const cells = new Map<string, GridCell>()
    let rows: string[]
    if (p.mode === 'calibrate') {
      const hs = new Set<number>(harmonics)
      for (const x of p.points) if (x.motor === motor) (speeds.add(x.speed), hs.add(x.harmonic))
      rows = [...hs].sort((a, b) => a - b).flatMap((h) => [`${h}+`, `${h}-`])
      for (const x of p.points) {
        if (x.motor !== motor) continue
        const row = `${x.harmonic}${x.dir > 0 ? '+' : '-'}`
        cells.set(gridKey(row, x.speed), { row, speed: x.speed, before: x.beforeUm, after: x.afterUm, ok: x.ok, count: 1 })
      }
    } else {
      rows = ['+', '-']
      const acc = new Map<string, { off: number[]; on: number[] }>()
      for (const r of p.runs) {
        if (r.motor !== motor) continue
        speeds.add(r.speed)
        const k = gridKey(r.dir > 0 ? '+' : '-', r.speed)
        const a = acc.get(k) ?? { off: [], on: [] }
        if (Number.isFinite(r.harmonicUm)) (r.arm === 'on' ? a.on : a.off).push(r.harmonicUm)
        acc.set(k, a)
      }
      for (const [k, a] of acc) {
        const [row, sp] = k.split('@')
        const mean = (v: number[]) => (v.length ? v.reduce((s, x) => s + x, 0) / v.length : null)
        cells.set(k, { row, speed: Number(sp), before: mean(a.off), after: mean(a.on), ok: true, count: a.off.length + a.on.length })
      }
    }
    const cur = p.current?.motor === motor ? p.current : null
    if (cur) speeds.add(cur.speed)
    return {
      motor,
      speeds: [...speeds].sort((a, b) => a - b),
      rows,
      cells,
      current: cur ? { dir: cur.dir > 0 ? '+' : '-', speed: cur.speed } : null,
    }
  })
}

// ---------------------------------------------------------------- profile

/** A table point: speed (mm/s), magnitude (rad), phase (rad). */
export type TablePoint = [number, number, number]
/** Tables by direction and harmonic: tables.pos[h], tables.neg[h]. */
export type Tables = { pos: Record<number, TablePoint[]>; neg: Record<number, TablePoint[]> }
export type ProfileMotor = { name: string; tables: Tables; fingerprint: Obj; calibrated: string | null; periodMm: number | null; dirInverted: boolean | null }
export type Profile = { harmonics: number[]; saved: string | null; calibration: string | null; motors: ProfileMotor[] }

function parseTables(v: Json): Tables {
  const out: Tables = { pos: {}, neg: {} }
  if (!isObj(v)) return out
  for (const d of ['pos', 'neg'] as const) {
    const byH = v[d]
    if (!isObj(byH)) continue
    for (const [h, pts] of Object.entries(byH)) {
      const hn = Number(h)
      if (!Number.isInteger(hn) || !Array.isArray(pts)) continue
      out[d][hn] = pts.filter((p): p is TablePoint => Array.isArray(p) && p.length === 3 && p.every((x) => typeof x === 'number' && Number.isFinite(x)))
    }
  }
  return out
}

export const hasTables = (t: Tables) => [...Object.values(t.pos), ...Object.values(t.neg)].some((p) => p.length > 0)

/** The electrical period in mm from a driver fingerprint: phases × step distance. */
export function fingerprintPeriod(fp: Obj | null | undefined): number | null {
  const phases = num(fp?.phases)
  const step = num(fp?.step_dist)
  if (num(fp?.period_mm) != null) return fp!.period_mm
  return phases != null && step != null ? phases * step : null
}

export function parseProfile(raw: Json): Profile | null {
  if (!isObj(raw) || !isObj(raw.steppers)) return null
  const motors = Object.entries(raw.steppers as Obj)
    .filter(([, m]) => isObj(m))
    .map(([name, m]) => ({
      name,
      tables: parseTables(m.tables),
      fingerprint: isObj(m.fingerprint) ? m.fingerprint : {},
      calibrated: str(m.calibrated),
      periodMm: fingerprintPeriod(m.fingerprint),
      dirInverted: typeof m.fingerprint?.dir_inverted === 'boolean' ? m.fingerprint.dir_inverted : null,
    }))
    .sort((a, b) => a.name.localeCompare(b.name))
  return { harmonics: nums(raw.harmonics).filter(Number.isFinite), saved: str(raw.saved), calibration: str(raw.calibration), motors }
}

// ---------------------------------------------------------------- reports

export type Change = { speed: number; change: number; offUm: number; onUm: number }

export type CalPoint = {
  speed: number
  dir: 1 | -1
  h: number
  freqHz: number
  beforeUm: number
  afterUm: number
  /** Complex displacement [re, im] in µm at the motor's angle. */
  before: [number, number] | null
  after: [number, number] | null
  ok: boolean
  why: string | null
}

export type CalMotor = {
  name: string
  periodMm: number
  speeds: number[]
  skipped: { speed: number; reason: string }[]
  keptPrevious: boolean
  points: CalPoint[]
  curve: { speed: number; offUm: number; onUm: number; change: number }[]
  summary: { change: number; offUm: number; onUm: number; lo: number | null; hi: number | null; worst: Change | null; best: Change | null; ok: number | null; n: number | null } | null
  tables: Tables
}

export type CalibrationReport = {
  kind: 'calibration'
  session: string
  finished: string | null
  source: string
  harmonics: number[]
  summary: string[]
  warnings: string[]
  motors: CalMotor[]
}

export type CompareCell = { speed: number; pairs: number; offUm: number; onUm: number; change: number | null; ci: [number, number] | null }
export type Comparison = {
  cells: CompareCell[]
  total: { change: number; ci: [number, number] | null; offUm: number; onUm: number } | null
  overall: number | null
  worst: Change | null
  best: Change | null
  bandHz: [number, number] | null
}

export type VerifyMotor = {
  name: string
  periodMm: number
  speeds: number[]
  skipped: { speed: number; reason: string }[]
  harmonic: Comparison | null
  band: Comparison | null
  perHarmonic: { speeds: number[]; harmonics: number[]; off: Record<number, number[]>; on: Record<number, number[]> } | null
  spectra: { edges: number[]; speeds: number[]; off: number[][]; on: number[][] } | null
  /** The mean off and on displacement phasor per speed and harmonic, direction +, over the repeats. */
  phasors: { speed: number; h: number; off: [number, number] | null; on: [number, number] | null }[]
}

export type VerifyReport = {
  kind: 'verify'
  session: string
  finished: string | null
  source: string
  harmonics: number[]
  repeats: number | null
  summary: string[]
  warnings: string[]
  motors: VerifyMotor[]
}

export type PhaseReport = CalibrationReport | VerifyReport

function parseChange(v: Json): Change | null {
  if (!isObj(v)) return null
  const speed = num(v.speed)
  const change = num(v.change)
  return speed != null && change != null ? { speed, change, offUm: num(v.off_um) ?? NaN, onUm: num(v.on_um) ?? NaN } : null
}

const parseSkipped = (v: Json) =>
  Array.isArray(v) ? v.flatMap((s: Obj) => (num(s?.speed) != null ? [{ speed: s.speed as number, reason: typeof s.reason === 'string' ? s.reason : '' }] : [])) : []

function parseCalMotor(name: string, m: Obj): CalMotor | null {
  const periodMm = num(m.period_mm) ?? fingerprintPeriod(m.fingerprint)
  if (periodMm == null || !(periodMm > 0)) return null
  const points: CalPoint[] = Array.isArray(m.points)
    ? m.points.flatMap((p: Obj) => {
        const speed = num(p?.speed)
        const dir = dirOf(p?.dir)
        const h = num(p?.h)
        const b = num(p?.before_um)
        if (speed == null || !dir || h == null || b == null) return []
        return [
          {
            speed,
            dir,
            h,
            freqHz: num(p.freq_hz) ?? (h * speed) / periodMm,
            beforeUm: b,
            // A point that kept no correction is unchanged; its after is only its last run's residual.
            afterUm: p.ok ? (num(p.after_um) ?? b) : b,
            before: pair(p.before_phasor_um),
            after: p.ok ? pair(p.after_phasor_um) : pair(p.before_phasor_um),
            ok: !!p.ok,
            why: str(p.why),
          },
        ]
      })
    : []
  const curve = Array.isArray(m.curve)
    ? m.curve.flatMap((c: Obj) => (num(c?.speed) != null && num(c?.off_um) != null && num(c?.on_um) != null ? [{ speed: c.speed, offUm: c.off_um, onUm: c.on_um, change: num(c.change) ?? c.on_um / c.off_um - 1 }] : []))
    : []
  const s = m.summary
  const speeds = nums(m.speeds).filter(Number.isFinite)
  return {
    name,
    periodMm,
    speeds: speeds.length ? speeds : [...new Set(points.map((p) => p.speed))].sort((a, b) => a - b),
    skipped: parseSkipped(m.skipped),
    keptPrevious: !!m.kept_previous,
    points,
    curve,
    summary:
      isObj(s) && num(s.change) != null
        ? { change: s.change, offUm: num(s.off_um) ?? NaN, onUm: num(s.on_um) ?? NaN, lo: num(s.lo), hi: num(s.hi), worst: parseChange(s.worst), best: parseChange(s.best), ok: num(s.ok), n: num(s.n) }
        : null,
    tables: parseTables(m.tables),
  }
}

function parseComparison(v: Json): Comparison | null {
  if (!isObj(v)) return null
  const cells: CompareCell[] = Array.isArray(v.cells)
    ? v.cells.flatMap((c: Obj) => (num(c?.speed) != null ? [{ speed: c.speed, pairs: num(c.pairs) ?? 0, offUm: num(c.off_um) ?? NaN, onUm: num(c.on_um) ?? NaN, change: num(c.change), ci: pair(c.ci) }] : []))
    : []
  const tot = v.total
  return {
    cells,
    total: isObj(tot) && num(tot.change) != null ? { change: tot.change, ci: pair(tot.ci), offUm: num(tot.off_um) ?? NaN, onUm: num(tot.on_um) ?? NaN } : null,
    overall: num(v.overall),
    worst: parseChange(v.worst),
    best: parseChange(v.best),
    bandHz: pair(v.band_hz),
  }
}

function parseVerifyMotor(name: string, m: Obj, rows: Obj[]): VerifyMotor | null {
  const periodMm = num(m.period_mm)
  if (periodMm == null || !(periodMm > 0)) return null
  const ph = m.per_harmonic
  let perHarmonic: VerifyMotor['perHarmonic'] = null
  if (isObj(ph) && isObj(ph.arms)) {
    const hs = nums(ph.harmonics).filter(Number.isFinite)
    const arm = (a: Json) => Object.fromEntries(hs.map((h) => [h, isObj(a) ? nums(a[String(h)]) : []]))
    perHarmonic = { speeds: nums(ph.speeds), harmonics: hs, off: arm(ph.arms.off), on: arm(ph.arms.on) }
  }
  const sp = m.spectra
  let spectra: VerifyMotor['spectra'] = null
  if (isObj(sp) && isObj(sp.arms) && Array.isArray(sp.edges)) {
    const mat = (a: Json) => (Array.isArray(a) ? a.map(nums) : [])
    spectra = { edges: nums(sp.edges), speeds: nums(sp.speeds), off: mat(sp.arms.off), on: mat(sp.arms.on) }
  }
  // Phasors for the toolhead trace: the mean over repeats of each arm's displacement phasor, direction +.
  const acc = new Map<string, { off: [number, number, number]; on: [number, number, number] }>()
  for (const r of rows) {
    if (r?.motor !== name || r.dir !== 1 || r.disturbed || !isObj(r.phasor_um)) continue
    const arm = r.arm === 'on' ? 'on' : r.arm === 'off' ? 'off' : null
    if (!arm || num(r.speed) == null) continue
    for (const [h, v] of Object.entries(r.phasor_um as Obj)) {
      const p = pair(v)
      if (!p) continue
      const k = `${r.speed}@${h}`
      const a = acc.get(k) ?? { off: [0, 0, 0], on: [0, 0, 0] }
      a[arm][0] += p[0]
      a[arm][1] += p[1]
      a[arm][2] += 1
      acc.set(k, a)
    }
  }
  const mean = (s: [number, number, number]): [number, number] | null => (s[2] ? [s[0] / s[2], s[1] / s[2]] : null)
  const phasors = [...acc].map(([k, a]) => {
    const [speed, h] = k.split('@').map(Number)
    return { speed, h, off: mean(a.off), on: mean(a.on) }
  })
  const speeds = nums(m.speeds).filter(Number.isFinite)
  return {
    name,
    periodMm,
    speeds,
    skipped: parseSkipped(m.skipped),
    harmonic: parseComparison(m.harmonic),
    band: parseComparison(m.band),
    perHarmonic,
    spectra,
    phasors,
  }
}

export function parseReport(raw: Json): PhaseReport | null {
  if (!isObj(raw) || !isObj(raw.motors)) return null
  const base = {
    session: str(raw.session) ?? '',
    finished: str(raw.finished),
    source: str(raw.source) ?? 'valve-oil',
    harmonics: nums(raw.harmonics).filter(Number.isFinite),
    summary: strings(raw.summary),
    warnings: strings(raw.warnings),
  }
  const entries = Object.entries(raw.motors as Obj)
    .filter(([, m]) => isObj(m))
    .sort(([a], [b]) => a.localeCompare(b))
  if (raw.format === 'vo-phase-correction-calibration') {
    const motors = entries.map(([n, m]) => parseCalMotor(n, m)).filter((m): m is CalMotor => !!m)
    return { kind: 'calibration', ...base, motors }
  }
  if (raw.format === 'vo-phase-correction-verify') {
    const rows = Array.isArray(raw.rows) ? (raw.rows as Obj[]) : []
    const motors = entries.map(([n, m]) => parseVerifyMotor(n, m, rows)).filter((m): m is VerifyMotor => !!m)
    return { kind: 'verify', ...base, repeats: num(raw.repeats), motors }
  }
  return null
}

// ---------------------------------------------------------------- report files

export type ReportEntry = { kind: 'calibration' | 'verify'; filename: string; path: string; time: number; session: string }

/** A session stamp (20261208-011209) as local time in ms. */
export function sessionTime(session: string): number | null {
  const m = /^(\d{4})(\d{2})(\d{2})[-_](\d{2})(\d{2})(\d{2})/.exec(session)
  if (!m) return null
  const [, y, mo, d, h, mi, s] = m
  const time = new Date(Number(y), Number(mo) - 1, Number(d), Number(h), Number(mi), Number(s)).getTime()
  return Number.isFinite(time) ? time : null
}

/** The folder's reports, newest first; the profile and progress files are left out. */
export function reportEntries(files: { filename: string; modified: number }[]): ReportEntry[] {
  return files
    .flatMap((f) => {
      const m = /^(calibration|verify)-(.+)\.json$/.exec(f.filename)
      if (!m) return []
      const session = m[2]
      return [{ kind: m[1] as 'calibration' | 'verify', filename: f.filename, path: `${PHASE_FOLDER}/${f.filename}`, time: sessionTime(session) ?? f.modified * 1000, session }]
    })
    .sort((a, b) => b.time - a.time || b.filename.localeCompare(a.filename))
}
