import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import {
  calibrateCommand,
  parseProfile,
  parseProgress,
  parseReport,
  phaseStatus,
  progressGrids,
  reportEntries,
  reportPath,
  verifyCommand,
  type CalibrationReport,
  type VerifyReport,
} from './phase-correction'
import {
  binCenters,
  binOf,
  blendGrid,
  calHarmonicCurves,
  calHeatmap,
  changeBars,
  ciCrossesZero,
  countUp,
  fillGaps,
  headline,
  landscape,
  motorRing,
  niceDown,
  psShift,
  psSin,
  residualRatios,
  ringPoints,
  ringRoughness,
  shiftModel,
  stepTimes,
  tableCurves,
  toolheadTrace,
  tracePhasors,
  worstSpeed,
} from './phase-math'

const FIXTURES = new URL('./fixtures/phase_correction/', import.meta.url)
const fixture = (name: string) => JSON.parse(readFileSync(new URL(name, FIXTURES), 'utf8'))
const SHIFT_VECTORS = new URL('../../../../rust/vo-services/src/phase_correction/testdata/shift_vectors.json', import.meta.url)

const plus5Cal = parseReport(fixture('plus5-upstream-calibration-20261208-011209.json')) as CalibrationReport
const plus5Verify = parseReport(fixture('plus5-upstream-verify-20261208-012433.json')) as VerifyReport
const plus5Profile = parseProfile(fixture('plus5-upstream-profile.json'))!
const simCal = parseReport(fixture('simulated-calibration-20261208-120000.json')) as CalibrationReport
const simVerify = parseReport(fixture('simulated-verify-20261208-121500.json')) as VerifyReport

describe('status', () => {
  it('reads the status object', () => {
    const s = phaseStatus({
      available: true,
      reason: null,
      enabled: true,
      phase: 'moving',
      progress: { done: 4, total: 48 },
      message: 'stepper_x 39 mm/s',
      motors: { stepper_y: { corrected: false, why: 'setup changed' }, stepper_x: { corrected: true, why: null } },
      last_report: '/home/qidi/printer_data/config/vo_phase_correction/calibration-20261208-011209.json',
      last_error: '',
    })
    expect(s).toMatchObject({ present: true, available: true, enabled: true, phase: 'moving', active: true, progress: { done: 4, total: 48 }, message: 'stepper_x 39 mm/s', lastError: null })
    expect(s.motors).toEqual([
      { name: 'stepper_x', corrected: true, why: null },
      { name: 'stepper_y', corrected: false, why: 'setup changed' },
    ])
    expect(s.lastReport).toBe('vo_phase_correction/calibration-20261208-011209.json')
  })

  it('reads an unavailable or missing module', () => {
    expect(phaseStatus({ available: false, reason: "QIDI's Klipper is running", enabled: false, phase: null })).toMatchObject({ present: true, available: false, reason: "QIDI's Klipper is running", active: false, progress: null })
    expect(phaseStatus({})).toMatchObject({ present: false, available: false, active: false, motors: [] })
    expect(phaseStatus(undefined).present).toBe(false)
    expect(phaseStatus({ phase: 'idle', progress: { done: 1, total: 0 } })).toMatchObject({ phase: null, progress: null })
  })

  it('takes report paths only for reports', () => {
    expect(reportPath('vo_phase_correction/verify-20261208-012433.json')).toBe('vo_phase_correction/verify-20261208-012433.json')
    expect(reportPath('/home/qidi/printer_data/config/vo_phase_correction/profile.json')).toBeNull()
    expect(reportPath(null)).toBeNull()
  })
})

describe('commands', () => {
  it('builds the measurement commands with plain numbers', () => {
    expect(calibrateCommand()).toBe('VO_PHASE_CORRECTION_CALIBRATE')
    expect(calibrateCommand({ stepper: 'stepper_x', maxSpeed: 200 })).toBe('VO_PHASE_CORRECTION_CALIBRATE STEPPER=stepper_x MAX_SPEED=200')
    expect(verifyCommand({ repeats: 3.4 })).toBe('VO_PHASE_CORRECTION_VERIFY REPEATS=3')
  })
})

describe('progress', () => {
  it('reads a calibration snapshot into a grid per motor', () => {
    const p = parseProgress(fixture('simulated-progress-calibrate.json'))!
    expect(p).toMatchObject({ mode: 'calibrate', done: 24, total: 48, current: { motor: 'stepper_y', speed: 19.5, dir: 1 } })
    expect(p.points.length).toBeGreaterThan(0)
    const grids = progressGrids(p, [1, 2, 4])
    expect(grids.map((g) => g.motor)).toEqual(['stepper_x', 'stepper_y'])
    const x = grids[0]
    expect(x.rows).toEqual(['1+', '1-', '2+', '2-', '4+', '4-'])
    expect(x.cells.size).toBe(p.points.filter((q) => q.motor === 'stepper_x').length)
    const first = p.points[0]
    expect(x.cells.get(`${first.harmonic}${first.dir > 0 ? '+' : '-'}@${first.speed}`)).toMatchObject({ before: first.beforeUm, after: first.afterUm, ok: first.ok })
    // The motor being measured has its speed column and direction marked.
    expect(grids[1].current).toEqual({ dir: '+', speed: 19.5 })
    expect(grids[0].current).toBeNull()
  })

  it('reads a verification snapshot into off and on per direction', () => {
    const p = parseProgress(fixture('simulated-progress-verify.json'))!
    expect(p.mode).toBe('verify')
    expect(p.runs.length).toBeGreaterThan(0)
    const g = progressGrids(p)[0]
    expect(g.rows).toEqual(['+', '-'])
    const runs = p.runs.filter((r) => r.motor === g.motor && r.dir === 1 && r.speed === g.speeds[0])
    const mean = (v: number[]) => v.reduce((a, b) => a + b, 0) / v.length
    const cell = g.cells.get(`+@${g.speeds[0]}`)!
    const off = runs.filter((r) => r.arm === 'off').map((r) => r.harmonicUm)
    const on = runs.filter((r) => r.arm === 'on').map((r) => r.harmonicUm)
    expect(cell.before).toBe(off.length ? mean(off) : null)
    expect(cell.after).toBe(on.length ? mean(on) : null)
  })

  it('refuses other files', () => {
    expect(parseProgress({ format: 'vo-phase-correction-calibration' })).toBeNull()
    expect(parseProgress(null)).toBeNull()
  })
})

describe('report files', () => {
  it('lists reports newest first, without the profile and progress', () => {
    const e = reportEntries([
      { filename: 'profile.json', modified: 1 },
      { filename: 'profile.prev.json', modified: 1 },
      { filename: 'progress.json', modified: 1 },
      { filename: 'calibration-20261208-011209.json', modified: 1 },
      { filename: 'verify-20261208-012433.json', modified: 1 },
      { filename: 'calibration-20261206-090000.json', modified: 1 },
    ])
    expect(e.map((x) => x.filename)).toEqual(['verify-20261208-012433.json', 'calibration-20261208-011209.json', 'calibration-20261206-090000.json'])
    expect(e[0]).toMatchObject({ kind: 'verify', path: 'vo_phase_correction/verify-20261208-012433.json', session: '20261208-012433' })
  })

  it('reads every fixture report and profile', () => {
    for (const r of [plus5Cal, simCal]) {
      expect(r.kind).toBe('calibration')
      expect(r.motors.map((m) => m.name)).toEqual(['stepper_x', 'stepper_y'])
      for (const m of r.motors) {
        expect(m.points.length).toBeGreaterThan(0)
        expect(m.curve.length).toBe(m.speeds.length)
        expect(m.summary).not.toBeNull()
      }
    }
    for (const r of [plus5Verify, simVerify]) {
      expect(r.kind).toBe('verify')
      for (const m of r.motors) {
        expect(m.harmonic?.cells.length).toBe(m.speeds.length)
        expect(m.spectra?.edges.length).toBe(101)
        expect(m.spectra?.off.length).toBe(m.spectra?.speeds.length)
        expect(m.phasors.length).toBeGreaterThan(0)
      }
    }
    expect(plus5Cal.source).toBe('upstream')
    expect(plus5Profile.motors.map((m) => m.name)).toEqual(['stepper_x', 'stepper_y'])
    expect(plus5Profile.motors[0].periodMm).toBeCloseTo(0.78, 9)
    expect(parseProfile(fixture('simulated-profile.json'))?.motors.length).toBe(2)
    expect(parseReport({ format: 'something-else', motors: {} })).toBeNull()
  })

  it('treats a point that kept no correction as unchanged', () => {
    const skipped = plus5Cal.motors[0].points.filter((p) => !p.ok)
    expect(skipped.length).toBeGreaterThan(0)
    for (const p of skipped) {
      expect(p.afterUm).toBe(p.beforeUm)
      expect(p.after).toEqual(p.before)
    }
  })

  it('reads the Plus 5 headlines', () => {
    expect(headline(plus5Verify.motors[0])).toMatchObject({ change: -0.8910246, ci: [-0.9046985, -0.8753888], worst: { speed: 9.8 } })
    expect(headline(plus5Verify.motors[0])!.band).toBeCloseTo(-0.58, 2)
    expect(headline(plus5Verify.motors[1])!.change).toBeCloseTo(-0.84, 2)
    expect(headline(plus5Cal.motors[0])).toMatchObject({ change: -0.9269435, ci: null, worst: { speed: 214.5 } })
    expect(countUp(-0.89, 0) === 0).toBe(true)
    expect(countUp(-0.89, 1)).toBe(-0.89)
    expect(Math.abs(countUp(-0.89, 0.5))).toBeLessThan(0.89)
  })
})

describe('the step filter matches the C filter', () => {
  const sv = JSON.parse(readFileSync(SHIFT_VECTORS, 'utf8'))
  const profile = parseProfile(sv.profile)!

  it('derives the default speed parameters', () => {
    for (const m of profile.motors) {
      const model = shiftModel(m.tables, profile.harmonics, sv.period_mm[m.name])
      const want = sv.params[m.name]
      for (const k of ['vmin', 'vfull', 'vfade0', 'vfade1', 'vband'] as const) expect(Math.abs(model[k] - want[k])).toBeLessThanOrEqual(1e-12)
    }
  })

  it('gives every test vector shift within 1e-9 mm', () => {
    expect(sv.vectors.length).toBeGreaterThan(100)
    let worst = 0
    for (const v of sv.vectors as { motor: string; v: number; angle: number; shift_mm: number; shift_mm_lut: number }[]) {
      const m = profile.motors.find((x) => x.name === v.motor)!
      const model = { ...shiftModel(m.tables, profile.harmonics, sv.period_mm[v.motor]), angle0: v.angle }
      const got = psShift(model, 0, v.v)
      worst = Math.max(worst, Math.abs(got - v.shift_mm_lut))
      expect(Math.abs(got - v.shift_mm_lut)).toBeLessThanOrEqual(1e-9)
      // The table's own error against sin(), far below a microstep.
      expect(Math.abs(got - v.shift_mm)).toBeLessThanOrEqual(1e-8)
    }
    expect(worst).toBeLessThan(1e-12)
  })

  it('uses the single-precision sine table', () => {
    expect(psSin(0)).toBe(0)
    expect(Math.abs(psSin(1) - Math.sin(1))).toBeLessThan(3e-7)
    expect(psSin(Infinity)).toBe(0)
    expect(psSin(-40.25)).toBeCloseTo(Math.sin(-40.25), 6)
  })

  it('times steps early where the shift is ahead', () => {
    const m = plus5Profile.motors[0]
    const model = shiftModel(m.tables, plus5Profile.harmonics, m.periodMm!)
    const s = stepTimes(model, 100, 0.00609375, m.periodMm!)
    expect(s.cmd.length).toBe(128)
    for (let j = 0; j < s.cmd.length; j++) {
      // A corrected step lands where position plus shift reaches the step's position.
      const t = s.corr[j] / 1e6
      expect(100 * t + psShift(model, 100 * t, 100)).toBeCloseTo(j * 0.00609375, 12)
      expect(s.delta[j]).toBeCloseTo(s.corr[j] - s.cmd[j], 9)
      // Ahead (a positive shift) means early.
      if (Math.abs(psShift(model, j * 0.00609375, 100)) > 1e-4) expect(Math.sign(s.delta[j])).toBe(-Math.sign(psShift(model, j * 0.00609375, 100)))
    }
    expect(Math.max(...s.delta.map(Math.abs))).toBeGreaterThan(1)
  })
})

describe('hero data', () => {
  const m = plus5Cal.motors[0]
  const hs = plus5Cal.harmonics
  const model = shiftModel(m.tables, hs, m.periodMm)

  it('draws a ring that gets rounder after the correction', () => {
    const speed = worstSpeed(m)!
    expect(speed).toBe(19.5)
    const ratios = residualRatios(m, speed, hs)
    for (const h of hs) expect(ratios[h]).toBeGreaterThan(0)
    expect(ratios[2]).toBeLessThan(0.1)
    const ring = motorRing(model, ratios, speed, m.periodMm)
    expect(ring.theta[0]).toBe(0)
    expect(ring.theta[ring.theta.length - 1]).toBeCloseTo(2 * Math.PI, 12)
    // Before is the correction negated.
    expect(ring.before[10]).toBeCloseTo(-psShift(model, (ring.theta[10] / (2 * Math.PI)) * m.periodMm, speed) * 1000, 12)
    expect(ringRoughness(ring.after, ring.radiusUm)).toBeLessThan(ringRoughness(ring.before, ring.radiusUm) * 0.3)
    expect(ring.radiusUm).toBeCloseTo((0.78 * 1000) / (2 * Math.PI), 9)
    // The factor, to two figures, puts the before ring's peak-to-peak at 25 to 30 % of the radius.
    const pp = (Math.max(...ring.before) - Math.min(...ring.before)) * ring.factor
    expect(pp / ring.radiusUm).toBeGreaterThanOrEqual(0.25)
    expect(pp / ring.radiusUm).toBeLessThanOrEqual(0.3)
    expect(Number(ring.factor.toPrecision(2))).toBe(ring.factor)
    const pts0 = ringPoints(ring, 0, 100, 0, 0)
    const pts1 = ringPoints(ring, 1, 100, 0, 0)
    expect(pts0.length).toBe(ring.theta.length)
    expect(pts0[0][0]).toBeCloseTo(0, 9)
    expect(Math.hypot(...pts1[0])).toBeCloseTo(100 + (ring.after[0] * ring.factor * 100) / ring.radiusUm, 9)
  })

  it('scales the ring of every fixture motor the same way', () => {
    for (const r of [plus5Cal, simCal])
      for (const mo of r.motors) {
        const sp = worstSpeed(mo)!
        const ring = motorRing(shiftModel(mo.tables, r.harmonics, mo.periodMm), residualRatios(mo, sp, r.harmonics), sp, mo.periodMm)
        const spread = ((Math.max(...ring.before) - Math.min(...ring.before)) * ring.factor) / ring.radiusUm
        expect(spread).toBeGreaterThanOrEqual(0.25)
        expect(spread).toBeLessThanOrEqual(0.3)
        expect(ringRoughness(ring.after, ring.radiusUm) * ring.factor).toBeLessThan(spread * 0.2)
      }
  })

  it('builds the toolhead trace from the measured phasors', () => {
    expect(toolheadTrace([{ h: 1, p: [2, 0] }], 1, 4)).toEqual([2, expect.closeTo(0, 12), -2, expect.closeTo(0, 12), 2])
    const amp = (v: number[]) => Math.max(...v) - Math.min(...v)
    const cal = tracePhasors(m, 19.5)
    expect(cal.off.map((p) => p.h).sort()).toEqual([1, 2, 4])
    expect(amp(toolheadTrace(cal.on))).toBeLessThan(amp(toolheadTrace(cal.off)) * 0.2)
    const v = plus5Verify.motors[0]
    const ver = tracePhasors(v, worstSpeed(v)!)
    expect(worstSpeed(v)).toBe(20.4)
    expect(amp(toolheadTrace(ver.on))).toBeLessThan(amp(toolheadTrace(ver.off)) * 0.2)
  })

  it('rounds the ring factor down to a round number', () => {
    expect(niceDown(7.3)).toBe(5)
    expect(niceDown(7.3, true)).toBe(6)
    expect(niceDown(0.034, true)).toBeCloseTo(0.03, 12)
  })
})

describe('calibration detail data', () => {
  const m = plus5Cal.motors[1]
  const hs = plus5Cal.harmonics

  it('lays out the heat map by harmonic and direction', () => {
    const map = calHeatmap(m, hs)
    expect(map.rows).toEqual([
      { h: 1, dir: 1 },
      { h: 1, dir: -1 },
      { h: 2, dir: 1 },
      { h: 2, dir: -1 },
      { h: 4, dir: 1 },
      { h: 4, dir: -1 },
    ])
    expect(map.speeds).toEqual(m.speeds)
    const p = m.points.find((q) => q.h === 2 && q.dir === -1 && q.speed === m.speeds[3])!
    expect(map.cells[3][3]).toEqual({ before: p.beforeUm, after: p.afterUm, ok: p.ok, why: p.why })
    expect(map.max).toBe(Math.max(...m.points.map((q) => q.beforeUm), ...m.points.map((q) => q.afterUm)))
    // H4 isn't measured where it passes the accelerometer's band: those cells stay empty.
    const filled = map.cells.flat().filter(Boolean).length
    expect(filled).toBe(m.points.length)
  })

  it('takes each harmonic as the RMS of both directions', () => {
    const c = calHarmonicCurves(m, hs)
    const pts = m.points.filter((q) => q.h === 1 && q.speed === m.speeds[0])
    expect(c[0].before[0]).toBeCloseTo(Math.sqrt(pts.reduce((a, q) => a + q.beforeUm ** 2, 0) / pts.length), 12)
    expect(c[0].before.length).toBe(m.speeds.length)
  })

  it('converts the stored correction to µm', () => {
    const curves = tableCurves(m.tables, hs, m.periodMm)
    expect(curves.length).toBe(6)
    const c = curves.find((x) => x.h === 2 && x.dir === 1)!
    const raw = m.tables.pos[2]
    expect(c.speeds).toEqual(raw.map((p) => p[0]))
    expect(c.um[0]).toBeCloseTo(((raw[0][1] * m.periodMm) / (2 * Math.PI)) * 1000, 12)
  })
})

describe('verification detail data', () => {
  const m = plus5Verify.motors[0]

  it('fades a bar whose interval crosses zero', () => {
    expect(ciCrossesZero([-0.4, -0.37])).toBe(false)
    expect(ciCrossesZero([-0.3, 0.1])).toBe(true)
    expect(ciCrossesZero([0.02, 0.3])).toBe(false)
    expect(ciCrossesZero(null)).toBe(true)
    const bars = changeBars(m.band, m.speeds)
    expect(bars.length).toBe(m.speeds.length)
    for (const [i, b] of bars.entries()) {
      const cell = m.band!.cells[i]
      expect(b.change).toBeCloseTo(cell.change! * 100, 9)
      expect(b.faded).toBe(cell.ci![0] <= 0 && cell.ci![1] >= 0)
    }
    expect(bars.some((b) => b.faded)).toBe(true)
    expect(changeBars(m.harmonic, m.speeds).some((b) => b.faded)).toBe(false)
  })

  it('bins on the log-spaced edges', () => {
    const edges = m.spectra!.edges
    const c = binCenters(edges)
    expect(c.length).toBe(100)
    expect(c[0]).toBeCloseTo(Math.sqrt(edges[0] * edges[1]), 12)
    expect(binOf(edges, 15)).toBe(0)
    expect(binOf(edges, 1499.999)).toBe(99)
    expect(binOf(edges, 14.9)).toBe(-1)
    expect(binOf(edges, 1500)).toBe(-1)
    expect(binOf(edges, c[42])).toBe(42)
    expect(fillGaps([NaN, 2, NaN, NaN, 5, NaN])).toEqual([2, 2, 2, 5, 5, 5])
    expect(fillGaps([NaN, NaN]).every(Number.isNaN)).toBe(true)
  })

  it('builds the landscape grid', () => {
    const land = landscape(m.spectra!)!
    expect(land.speeds).toEqual(m.spectra!.speeds)
    expect(land.off.length).toBe(land.speeds.length)
    for (const row of [...land.off, ...land.on, ...land.change]) expect(row.length).toBe(land.freqs.length)
    // Bins with no line at any speed are left out, so the grid ends where the accelerometer's band does.
    expect(land.freqs.length).toBeLessThan(100)
    expect(land.freqs[land.freqs.length - 1]).toBeLessThan(800)
    expect(land.hi - land.lo).toBe(48)
    for (const row of [...land.off, ...land.on]) for (const v of row) expect(v >= land.lo && v <= land.hi).toBe(true)
    // The largest off value is the top, in dB re 1 µm.
    const top = Math.max(...m.spectra!.off.flat().filter((v) => v > 0), ...m.spectra!.on.flat().filter((v) => v > 0))
    expect(land.hi).toBeCloseTo(20 * Math.log10(top), 9)
    // The motor harmonics' ridges sink: at H2 of 20.4 mm/s the change is well below zero.
    const i = land.speeds.indexOf(20.4)
    const j = land.freqs.findIndex((_, k) => k === land.freqs.length - 1 || land.freqs[k + 1] > (2 * 20.4) / m.periodMm)
    expect(land.change[i][j]).toBeLessThan(-10)
    expect(land.change.flat().some(Number.isNaN)).toBe(true)
    const mid = blendGrid(land.off, land.on, 0.5)
    expect(blendGrid(land.off, land.on, 0)).toEqual(land.off)
    expect(blendGrid(land.off, land.on, 1)).toEqual(land.on)
    expect(mid[i][j]).toBeCloseTo((land.off[i][j] + land.on[i][j]) / 2, 9)
  })
})
