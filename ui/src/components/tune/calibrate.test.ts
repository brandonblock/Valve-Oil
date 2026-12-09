import { describe, it, expect } from 'vitest'
import { consoleLines, lastProbeAccuracy, sampleScale, tiltScrews } from './calibrate'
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
  const config = { screw1: [30, 30], screw1_name: 'Front left', screw2: [345, 30], screw2_name: 'Front right' }

  it('lists the screws before the first run, when Klipper reports an empty list', () => {
    expect(tiltScrews(config, { results: [] }).map((s) => [s.name, s.adjust])).toEqual([
      ['Front left', null],
      ['Front right', null],
    ])
  })

  it('gives each screw its turn and its height against the base screw', () => {
    const [base, other] = tiltScrews(config, {
      results: { screw1: { z: 2.5, sign: 'CW', adjust: '00:00', is_base: true }, screw2: { z: 2.4, sign: 'CCW', adjust: '01:15', is_base: false } },
    })
    expect(base.isBase).toBe(true)
    expect(other).toMatchObject({ sign: 'CCW', minutes: 75 })
    expect(other.relativeZ).toBeCloseTo(-0.1)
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
