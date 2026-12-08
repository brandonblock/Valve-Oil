// Motion's scales, peak labels, the live data it keeps, and how it reads a running test.
import { describe, expect, it } from 'vitest'
import { columnBins, decadeTicks, fmtPow, freqTicks, LevelWindow, linear, median, meterPercent, peakText, placePeakLabels, PowerRange, quieterSide } from './scales'
import { LiveData, responsePlane, WATERFALL_ROWS } from './live-data'
import { powerLevel, type SpectrumFrame, type TracesFrame } from './live-protocol'
import { holdBlock, holdRange, parseMeasurement, savedShaper, sweepFraction, SweepPace } from './motion-tools'
import { measurementText, runProgress } from './run-progress'
import { summary } from './rail-summary'
import { shakeTuneStatus } from '../shaketune'

describe('scales', () => {
  it('writes powers as the axis does', () => {
    expect(fmtPow(1e6)).toBe('1M')
    expect(fmtPow(100000)).toBe('100k')
    expect(fmtPow(2500)).toBe('2.5k')
    expect(fmtPow(10)).toBe('10')
    expect(fmtPow(0.1)).toBe('0.1')
    expect(fmtPow(0.012)).toBe('0.01')
    expect(fmtPow(3e9)).toBe('3G')
    expect(fmtPow(0)).toBe('0')
  })

  it('ticks frequencies every 10, 20 or 50 Hz by range', () => {
    expect(freqTicks(0, 200)).toEqual([0, 20, 40, 60, 80, 100, 120, 140, 160, 180, 200])
    expect(freqTicks(0, 150)).toEqual([0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120, 130, 140, 150])
    expect(freqTicks(0, 400)).toEqual([0, 50, 100, 150, 200, 250, 300, 350, 400])
    expect(freqTicks(5, 33)).toEqual([10, 20, 30])
  })

  it('spaces frequency labels for the plot’s width', () => {
    expect(freqTicks(0, 200, 800)).toEqual([0, 20, 40, 60, 80, 100, 120, 140, 160, 180, 200])
    expect(freqTicks(0, 200, 280)).toEqual([0, 50, 100, 150, 200])
    expect(freqTicks(0, 200, 140)).toEqual([0, 100, 200])
  })

  it('ticks whole decades', () => {
    expect(decadeTicks(1, 5.6)).toEqual([1, 2, 3, 4, 5])
    expect(decadeTicks(-0.5, 1)).toEqual([0, 1])
  })

  it('maps linearly', () => {
    const X = linear(0, 200, 46, 846)
    expect(X(0)).toBe(46)
    expect(X(100)).toBe(446)
    expect(X(200)).toBe(846)
  })

  it('takes the median of finite values', () => {
    expect(median([5, 1, 3, NaN, Infinity])).toBe(3)
    expect(median([1, 2, 3, 4], 1, 3)).toBe(3)
    expect(median([])).toBeNaN()
  })

  it('puts the power axis’s bottom a decade under the noise floor and keeps it through small changes', () => {
    const r = new PowerRange()
    r.update(1.7, 3, 1 / 60) // floor 50, peak 1000
    expect(r.lo).toBe(1)
    expect(r.hi).toBeGreaterThanOrEqual(5)
    for (let i = 0; i < 600; i++) r.update(2.3, 3, 1 / 60) // floor rises to 200: still within a decade
    expect(r.lo).toBe(1)
    for (let i = 0; i < 600; i++) r.update(3.8, 4, 1 / 60) // floor 6300
    expect(r.lo).toBe(3)
  })

  it('leaves room over a peak and eases back down after it', () => {
    const r = new PowerRange()
    r.update(1.7, 7, 1 / 60)
    const high = r.hi
    expect(high).toBeCloseTo(7 + Math.log10(6), 5)
    for (let i = 0; i < 60; i++) r.update(1.7, 3, 1 / 60)
    expect(r.hi).toBeLessThan(high)
    expect(r.hi).toBeGreaterThan(high - 1)
    for (let i = 0; i < 6000; i++) r.update(1.7, 3, 1 / 60)
    expect(r.hi).toBe(r.lo + 4)
  })

  it('colours the waterfall from just under the floor to the strongest level seen lately', () => {
    const w = new LevelWindow()
    w.update(1.7, 6, 0.1)
    expect(w.lo).toBeCloseTo(1.4, 5)
    expect(w.hi).toBe(6)
    w.update(1.7, 2, 0.1)
    expect(w.hi).toBeCloseTo(5.995, 5)
    w.update(1.7, 1.8, 100)
    expect(w.hi).toBeCloseTo(w.lo + 3.5, 5)
  })

  it('reads fractional bins for each waterfall column', () => {
    const c = columnBins(4, 0, 200, 0.78125, 513)
    expect([...c].map((v) => Math.round(v * 100) / 100)).toEqual([32, 96, 160, 224])
    expect(columnBins(2, 390, 410, 0.78125, 513)[1]).toBe(512)
  })

  it('places meters on a log scale from 10 to 20,000 mm/s²', () => {
    expect(meterPercent(5)).toBe(0)
    expect(meterPercent(10)).toBe(0)
    expect(meterPercent(20000)).toBe(100)
    expect(meterPercent(1e6)).toBe(100)
    expect(meterPercent(Math.sqrt(10 * 20000))).toBeCloseTo(50, 5)
  })

  it('puts the big readout over the quieter side', () => {
    const loudLeft = Float32Array.from({ length: 90 }, (_, i) => (i < 30 ? 5 : 2))
    expect(quieterSide(loudLeft, 0, 90, 'left')).toBe('right')
    expect(quieterSide(loudLeft, 0, 90, 'right')).toBe('right')
    const loudRight = Float32Array.from({ length: 90 }, (_, i) => (i >= 60 ? 5 : 2))
    expect(quieterSide(loudRight, 0, 90, 'right')).toBe('left')
    // Close levels keep the side.
    const even = Float32Array.from({ length: 90 }, (_, i) => (i >= 60 ? 2.3 : 2))
    expect(quieterSide(even, 0, 90, 'right')).toBe('right')
  })
})

describe('peak labels', () => {
  const measure = (t: string) => t.length * 6

  it('labels a peak with its frequency to 0.1 Hz', () => {
    expect(peakText(42.249)).toBe('42.2 Hz')
    expect(peakText(133.33)).toBe('133.3 Hz')
  })

  it('sits each pill 16 px over its peak, under the plot’s top', () => {
    const [a, b] = placePeakLabels(
      [
        { x: 100, y: 200, text: '42.2 Hz' },
        { x: 400, y: 20, text: '133.3 Hz' },
      ],
      measure,
      14,
      300,
    )
    expect(a).toMatchObject({ x: 100, y: 184, dotY: 200, width: 7 * 6 + 14 })
    expect(b.y).toBe(14 + 9)
  })

  it('moves a pill that would overlap another above it, or below at the top', () => {
    const labels = placePeakLabels(
      [
        { x: 100, y: 100, text: '38.6 Hz' },
        { x: 120, y: 105, text: '42.2 Hz' },
      ],
      measure,
      14,
      300,
    )
    expect(labels[0].y).toBe(84)
    expect(labels[1].y).toBe(84 - 18 - 3)
    const top = placePeakLabels(
      [
        { x: 100, y: 25, text: '38.6 Hz' },
        { x: 110, y: 30, text: '42.2 Hz' },
      ],
      measure,
      14,
      300,
    )
    expect(top[0].y).toBe(23)
    expect(top[1].y).toBe(23 + 18 + 3)
  })

  it('leaves pills far apart where they are', () => {
    const labels = placePeakLabels(
      [
        { x: 100, y: 100, text: '38.6 Hz' },
        { x: 400, y: 100, text: '94.5 Hz' },
      ],
      measure,
      14,
      300,
    )
    expect(labels.map((l) => l.y)).toEqual([84, 84])
  })
})

const frame = (over: Partial<SpectrumFrame> = {}, levels: number[] = [12000, 13000, 14000, 13000]): SpectrumFrame => {
  const plane = () => Uint16Array.from(levels)
  return { type: 'spectrum', freq: null, binWidth: 1, sampleRate: 1600, readErrors: 0, overflows: 0, dropped: 0, seq: 0, x: plane(), y: plane(), z: plane(), sum: plane(), phase: '', ...over }
}

describe('live data', () => {
  it('eases the drawn spectrum towards a new frame', () => {
    const d = new LiveData()
    d.pushSpectrum(frame())
    d.tick(1000)
    expect([...d.shown.sum]).toEqual([2, 3, 4, 3])
    d.pushSpectrum(frame({}, [14000, 13000, 14000, 13000]))
    d.tick(1000 + 70)
    expect(d.shown.sum[0]).toBeGreaterThan(2.5)
    expect(d.shown.sum[0]).toBeLessThan(4)
    for (let t = 1100; t < 2000; t += 16) d.tick(t)
    expect(d.shown.sum[0]).toBeCloseTo(4, 3)
  })

  it('holds the highest levels until reset', () => {
    const d = new LiveData()
    d.pushSpectrum(frame({}, [15000, 10000]))
    d.pushSpectrum(frame({}, [11000, 12000]))
    expect([...d.hold]).toEqual([5, 2])
    d.resetHold()
    d.pushSpectrum(frame({}, [11000, 12000]))
    expect([...d.hold]).toEqual([1, 2])
  })

  it('keeps waterfall rows in a ring', () => {
    const d = new LiveData()
    for (let i = 0; i < WATERFALL_ROWS + 3; i++) d.pushSpectrum(frame({ seq: i }))
    expect(d.rowCount).toBe(WATERFALL_ROWS + 3)
    expect(d.rows.filter(Boolean)).toHaveLength(WATERFALL_ROWS)
  })

  it('freezes the drawing, not the data', () => {
    const d = new LiveData()
    d.pushSpectrum(frame())
    d.tick(0)
    d.frozen = true
    d.pushSpectrum(frame({}, [16000, 16000, 16000, 16000]))
    d.tick(5000)
    expect(d.shown.sum[0]).toBe(2)
    expect(d.version).toBe(2)
  })

  it('builds a running test’s response near the excitation, per measurement', () => {
    const d = new LiveData()
    d.trackResponse = true
    const levels = Array.from({ length: 20 }, () => powerLevel(10))
    levels[10] = powerLevel(1000)
    d.pushSpectrum(frame({ freq: 10, phase: 'X' }, levels))
    const r = d.response!
    expect(r.plane).toBe('x')
    // ±1.5 Hz of 10 Hz at 1 Hz bins
    expect([...r.seen].map((s, i) => (s ? i : -1)).filter((i) => i >= 0)).toEqual([8, 9, 10, 11, 12])
    expect(r.power[10]).toBeCloseTo(1000, 3)
    // A weaker frame at the same frequency keeps the largest.
    d.pushSpectrum(frame({ freq: 10, phase: 'X' }, Array.from({ length: 20 }, () => powerLevel(1))))
    expect(d.response!.power[10]).toBeCloseTo(1000, 3)
    // The next axis starts a new curve.
    d.pushSpectrum(frame({ freq: 5, phase: 'Y' }, levels))
    expect(d.response!.plane).toBe('y')
    expect(d.response!.seen[10]).toBe(0)
  })

  it('builds nothing without a frequency or while not tracking', () => {
    const d = new LiveData()
    d.pushSpectrum(frame({ freq: 10, phase: 'X' }))
    expect(d.response).toBeNull()
    d.trackResponse = true
    d.pushSpectrum(frame({ freq: null, phase: 'X' }))
    expect(d.response).toBeNull()
  })

  it('reads the plane a measurement shakes', () => {
    expect(responsePlane('X', null)).toBe('x')
    expect(responsePlane('hold_y', null)).toBe('y')
    expect(responsePlane('', 'x')).toBe('x')
    expect(responsePlane('A', null)).toBe('sum')
    expect(responsePlane('', null)).toBe('sum')
  })

  it('keeps the traces’ last seconds and each axis’s level', () => {
    const d = new LiveData()
    const k = 40
    const tr = (v: number): TracesFrame => ({ type: 'traces', rate: 400, time: 1, x: new Int16Array(k).fill(v), y: new Int16Array(k).fill(-v), z: new Int16Array(k) })
    for (let i = 0; i < 30; i++) d.pushTraces(tr(25), i * 100)
    expect(d.written).toBe(1200)
    expect(d.traces.x).toHaveLength(1000)
    expect(d.traces.x[(d.written - 1) % 1000]).toBe(100)
    expect(d.rms.x).toBeCloseTo(100, 6)
    expect(d.rms.y).toBeCloseTo(100, 6)
    expect(d.rms.z).toBe(0)
    expect(d.tracesAt).toBe(2900)
  })
})

describe('tools', () => {
  it('reads measurement names', () => {
    expect(parseMeasurement('X')).toEqual({ kind: 'axis', axis: 'X' })
    expect(parseMeasurement('B')).toEqual({ kind: 'belt', belt: 'B' })
    expect(parseMeasurement('CoreXZ_Z')).toEqual({ kind: 'belt', belt: 'Z' })
    expect(parseMeasurement('vib_an45_00sp12_50')).toEqual({ kind: 'speed', angle: 45, speed: 12.5 })
    expect(parseMeasurement('vib_an135_00sp200_00')).toEqual({ kind: 'speed', angle: 135, speed: 200 })
    expect(parseMeasurement('axesmap_Z')).toEqual({ kind: 'move', axis: 'Z' })
    expect(parseMeasurement('hold_x')).toEqual({ kind: 'axis', axis: 'X' })
    expect(parseMeasurement('Y', 'axes_map')).toEqual({ kind: 'move', axis: 'Y' })
    expect(parseMeasurement('')).toBeNull()
    expect(parseMeasurement('something')).toEqual({ kind: 'other', name: 'something' })
  })

  it('says a measurement in words', () => {
    expect(measurementText(parseMeasurement('X'))).toBe('Shaking X')
    expect(measurementText(parseMeasurement('A'))).toBe('Belt A')
    expect(measurementText(parseMeasurement('vib_an45_00sp12_50'))).toBe('45° · 12.5 mm/s')
    expect(measurementText(parseMeasurement('axesmap_Z'))).toBe('Moving Z')
    expect(measurementText(null)).toBe('Measuring')
  })

  it('times a sweep from the frequencies it reports', () => {
    expect(sweepFraction(69.15, 5, 133.3)).toBeCloseTo(0.5, 3)
    expect(sweepFraction(1, 5, 133.3)).toBe(0)
    const p = new SweepPace()
    expect(p.remaining(10, 133)).toBeNull()
    expect(p.remaining(10, 133, 1)).toBe(123)
    for (let t = 0; t <= 10; t++) p.update(5 + 8 * t, t)
    expect(p.rate).toBeCloseTo(8, 6)
    expect(p.remaining(85, 133)).toBeCloseTo(6, 6)
    p.update(5, 11) // the next axis starts again
    expect(p.rate).toBe(0)
  })

  it('reads the saved shaper per axis', () => {
    expect(savedShaper({ shaper_type_x: 'mzv', shaper_freq_x: 41.6, damping_ratio_x: 0.1 }, 'x')).toEqual({ type: 'MZV', freq: 41.6, damping: 0.1 })
    expect(savedShaper({ shaper_type: 'ei', shaper_freq_y: 38 }, 'y')).toEqual({ type: 'EI', freq: 38, damping: null })
    expect(savedShaper({ shaper_type_x: 'mzv', shaper_freq_x: 0 }, 'x')).toBeNull()
    expect(savedShaper(undefined, 'x')).toBeNull()
  })

  it('bounds the slider by the resonance tester', () => {
    expect(holdRange(133.33)).toEqual({ min: 5, max: 133 })
    expect(holdRange(200)).toEqual({ min: 5, max: 200 })
    expect(holdRange(undefined)).toEqual({ min: 5, max: 133 })
  })

  it('gives the first reason Shake can’t start', () => {
    const ok = { printing: false, paused: false, busy: false, running: false, homed: true, streaming: true }
    expect(holdBlock(ok)).toBeNull()
    expect(holdBlock({ ...ok, printing: true, homed: false })).toBe('printing')
    expect(holdBlock({ ...ok, paused: true, printing: true })).toBe('paused')
    expect(holdBlock({ ...ok, running: true })).toBe('running')
    expect(holdBlock({ ...ok, busy: true })).toBe('busy')
    expect(holdBlock({ ...ok, homed: false })).toBe('not_homed')
    expect(holdBlock({ ...ok, streaming: false })).toBe('offline')
  })
})

describe('run progress', () => {
  const plan = { from: 5, to: 133.3, parts: ['X', 'Y'] }

  it('follows a sweep through both axes', () => {
    const s = shakeTuneStatus({ active: true, tool: 'input_shaper', stage: 'moving', phase: 'Y' })
    const p = runProgress(s, { freq: 69.15, phase: 'Y' }, plan, 64.2)!
    expect(p.fraction).toBeCloseTo(0.75, 3)
    expect(p.what).toBe('Shaking Y')
    expect(p.freq).toBe(69.15)
    expect(p.detail).toBe('65 s left')
  })

  it('counts the steps of a stepped tool', () => {
    const s = shakeTuneStatus({ active: true, tool: 'vibrations', stage: 'moving', phase: 'vib_an135_00sp100_00', step: 61, steps: 80 })
    const p = runProgress(s, null, null, null)!
    expect(p.fraction).toBeCloseTo(0.75, 3)
    expect(p.what).toBe('135° · 100 mm/s')
    expect(p.detail).toBe('61 of 80')
  })

  it('says when it analyzes, and nothing when no tool runs', () => {
    expect(runProgress(shakeTuneStatus({ active: true, tool: 'belts', stage: 'analyzing' }), null, null, null)).toMatchObject({ analyzing: true, fraction: null, what: 'Analyzing' })
    expect(runProgress(shakeTuneStatus({ active: false }), null, null, null)).toBeNull()
  })
})

describe('rail values', () => {
  it('shows saved shapers before the last result', () => {
    expect(summary('input_shaper', null, { shaper_type_x: 'mzv', shaper_freq_x: 41.6, shaper_type_y: 'mzv', shaper_freq_y: 38.2 })).toBe('X MZV 41.6 · Y MZV 38.2')
    expect(summary('input_shaper', null, {})).toBeNull()
  })
})
