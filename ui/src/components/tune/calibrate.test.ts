import { describe, it, expect } from 'vitest'
import { acceptedScrews, configScrews, consoleLines, endstopStates, formatOffset, formatTurn, lastProbeAccuracy, probingScrew, sampleScale, screwSummary, tiltPasses, tiltScrews } from './calibrate'
import { meshProfiles, meshScale, meshStats } from './mesh'

const lines = (...texts: string[]) => consoleLines(texts.map((text, time) => ({ text, time })))

describe('lastProbeAccuracy', () => {
  it('reads the latest result with where it probed', () => {
    const r = lastProbeAccuracy(
      lines(
        '// PROBE_ACCURACY at X:195.000 Y:195.000 Z:10.000 (samples=20 retract=2.000 speed=5.0 lift_speed=5.0)\n',
        '// probe at 195.000,195.000 is z=0.012500',
        '// probe accuracy results: maximum 0.012500, minimum 0.002500, range 0.010000, average 0.007875, median 0.007500, standard deviation 0.002658',
      ),
    )
    expect(r).toMatchObject({ range: 0.01, deviation: 0.002658, samples: 20, at: 'X195 Y195' })
  })

  it('keeps each sample when the console holds the whole run', () => {
    const r = lastProbeAccuracy(
      lines(
        '// PROBE_ACCURACY at X:195.000 Y:195.000 Z:10.000 (samples=3 retract=2.000 speed=5.0 lift_speed=5.0)\n',
        '// probe at 195.000,195.000 is z=0.012500',
        '// probe at 195.000,195.000 is z=0.010000',
        '// probe at 195.000,195.000 is z=0.011250',
        '// probe accuracy results: maximum 0.012500, minimum 0.010000, range 0.002500, average 0.011250, median 0.011250, standard deviation 0.001021',
      ),
    )
    expect(r?.points).toEqual([0.0125, 0.01, 0.01125])
  })

  it('draws no samples from a partial run', () => {
    const r = lastProbeAccuracy(
      lines(
        '// PROBE_ACCURACY at X:195.000 Y:195.000 Z:10.000 (samples=20 retract=2.000 speed=5.0 lift_speed=5.0)\n',
        '// probe at 195.000,195.000 is z=0.012500',
        '// probe accuracy results: maximum 0.012500, minimum 0.002500, range 0.010000, average 0.007875, median 0.007500, standard deviation 0.002658',
      ),
    )
    expect(r?.points).toEqual([])
  })

  it('is null without a result', () => {
    expect(lastProbeAccuracy(lines('// probe at 195.000,195.000 is z=0.012500'))).toBeNull()
  })
})

describe('sampleScale', () => {
  it('holds every sample within three round steps', () => {
    expect(sampleScale([-3.75, 0, 3.75])).toEqual({ step: 2, limit: 6 })
    expect(sampleScale([-40, 12])).toEqual({ step: 20, limit: 60 })
  })

  it('keeps one step either side when every sample is the same', () => {
    expect(sampleScale([0, 0, 0])).toEqual({ step: 1, limit: 1 })
  })
})

describe('tiltScrews', () => {
  const config = { screw1: [30, 30], screw1_name: 'Front left', screw2: [345, 30], screw2_name: 'Front right', screw3: [345, 345], screw3_name: 'Rear right' }

  it('lists the screws before the first run, when Klipper reports an empty list', () => {
    const screws = tiltScrews(config, { results: [] })
    expect(screws.map((s) => [s.name, s.adjust])).toEqual([
      ['Front left', null],
      ['Front right', null],
      ['Rear right', null],
    ])
    expect(screwSummary(screws)).toEqual({ checked: false, toTurn: 0, maxDeviation: null })
  })

  it('gives each screw its turn, its height against the base screw, and whether it is level', () => {
    const [base, level, off] = tiltScrews(config, {
      results: {
        screw1: { z: 2.5, sign: 'CW', adjust: '00:00', is_base: true },
        screw2: { z: 2.497, sign: 'CW', adjust: '00:05', is_base: false },
        screw3: { z: 3.375, sign: 'CCW', adjust: '01:15', is_base: false },
      },
    })
    expect(base).toMatchObject({ isBase: true, level: false })
    expect(level).toMatchObject({ minutes: 5, level: true })
    expect(off).toMatchObject({ sign: 'CCW', minutes: 75, level: false })
    expect(off.relativeZ).toBeCloseTo(0.875)
    const summary = screwSummary([base, level, off])
    expect(summary).toMatchObject({ checked: true, toTurn: 1 })
    expect(summary.maxDeviation).toBeCloseTo(0.875)
  })

  it('counts six minutes of a turn as needing a turn', () => {
    const screws = tiltScrews(config, { results: { screw1: { z: 2.5, sign: 'CW', adjust: '00:00', is_base: true }, screw2: { z: 2.5, sign: 'CW', adjust: '00:06', is_base: false } } })
    expect(screws[1].level).toBe(false)
  })
})

describe('configScrews', () => {
  it("names a screw Klipper named for its place by its number", () => {
    expect(configScrews({ screw1: [30, 30], screw1_name: 'Front left', screw2: [30, 345], screw2_name: 'screw at 30.000,345.000', screw3: [345, 345] }).map((s) => s.name)).toEqual(['Front left', 'Screw 2', 'Screw 3'])
  })
})

describe('formatting a screw', () => {
  it('writes turns as Klipper does and heights with their sign', () => {
    expect(formatTurn(75)).toBe('01:15')
    expect(formatTurn(3)).toBe('00:03')
    expect(formatOffset(0.175)).toBe('+0.175')
    expect(formatOffset(-0.875)).toBe('\u2212' + '0.875')
  })
})

describe('probingScrew', () => {
  const screws = configScrews({ screw1: [30, 30], screw2: [345, 30], screw3: [345, 345], screw4: [30, 345] })
  const at = (time: number, ...texts: string[]) => consoleLines(texts.map((text) => ({ text, time })))

  it('starts at the first screw before any probe', () => {
    expect(probingScrew(screws, at(5, '// probe at 345.000,345.000 is z=2.4'), 10)).toBe(0)
  })

  it('follows the latest probe since the check began, to the nearest screw', () => {
    const lines = [...at(5, '// probe at 30.000,345.000 is z=2.4'), ...at(12, '// probe at 30.000,30.000 is z=2.46', '// probe at 344.200,31.000 is z=2.43', '// Retries: 0/4')]
    expect(probingScrew(screws, lines, 10)).toBe(1)
  })
})

describe('acceptedScrews', () => {
  it('counts back from the current screw, wrapping round', () => {
    expect([...acceptedScrews(1, 1, 4)]).toEqual([0])
    expect([...acceptedScrews(0, 2, 4)].sort()).toEqual([2, 3])
    expect(acceptedScrews(2, -1, 4).size).toBe(0)
  })
})

describe('meshProfiles', () => {
  it('lists an unsaved loaded mesh as adaptive, default first', () => {
    const profiles = meshProfiles({
      profile_name: 'adaptive',
      mesh_matrix: [
        [0, 0.1],
        [0.2, 0.3],
      ],
      profiles: { pei: { points: [[0, 0.05]], mesh_params: {} }, default: { points: [[-0.1, 0.1]], mesh_params: {} } },
    })
    expect(profiles.map((p) => [p.name, p.active, p.adaptive])).toEqual([
      ['default', false, false],
      ['adaptive', true, true],
      ['pei', false, false],
    ])
    expect(profiles[0].range).toBeCloseTo(0.2)
  })
})

describe('meshScale', () => {
  it('centres a bed soak change map on no change', () => {
    const s = meshScale(meshStats([[-0.02, 0.01]]), 0.2, 2, true)
    expect(s.zMin).toBeCloseTo(-0.02)
    expect(s.zMax).toBeCloseTo(0.02)
  })

  it('widens the colour range by the colour scale, as Fluidd does', () => {
    const s = meshScale(meshStats([[-0.05, 0.05]]), 0.2, 2)
    expect(s.zMin).toBeCloseTo(-0.15)
    expect(s.zMax).toBeCloseTo(0.15)
    expect([s.zBoxMin, s.zBoxMax]).toEqual([-1, 1])
  })
})

describe('endstopStates', () => {
  it('shows a Refresh until the printer reports a newer query, then that query', () => {
    const before = { x: 'open', y: 'open', z: 'open' }
    const refreshed = { states: { x: 'TRIGGERED', y: 'open', z: 'open' }, over: JSON.stringify(before) }
    expect(endstopStates(before, refreshed)).toEqual({ x: 'TRIGGERED', y: 'open', z: 'open' })
    // QUERY_ENDSTOPS typed in the console later.
    expect(endstopStates({ x: 0, y: 1, z: 0 }, refreshed)).toEqual({ x: 'open', y: 'TRIGGERED', z: 'open' })
  })

  it('shows the last query when there was no Refresh, and nothing before any query', () => {
    expect(endstopStates({ x: 'TRIGGERED', y: 0 }, null)).toEqual({ x: 'TRIGGERED', y: 'open' })
    expect(endstopStates(undefined, null)).toBeNull()
    expect(endstopStates(undefined, { states: { x: 'open' }, over: 'null' })).toEqual({ x: 'open' })
  })
})

describe('tiltPasses', () => {
  const pass = (...heights: number[]) => ({ probed_points: heights.map((z, i) => [15 + i * 360, 202.5, z, 0]), adjustments: { stepper_z: 0, stepper_z1: 0 } })

  it('reads how far apart the points were on each pass', () => {
    const r = tiltPasses({ applied: true, retry_tolerance: 0.05, iterations: [pass(0.4, 0.1), pass(-0.01, 0.01)] })
    expect(r?.tolerance).toBe(0.05)
    expect(r?.passes.map((d) => d.toFixed(3))).toEqual(['0.300', '0.020'])
  })

  it('has nothing before a run, or from a Klipper that reports no passes', () => {
    expect(tiltPasses(undefined)).toBeNull()
    expect(tiltPasses({ applied: true })).toBeNull()
    expect(tiltPasses({ applied: false, retry_tolerance: 0.05, iterations: [] })).toBeNull()
  })
})
