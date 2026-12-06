import { describe, expect, it } from 'vitest'
import { startStages } from './start-stages'

const STATUS = {
  stages: ['homing', 'load', 'clean_nozzle', 'heat_bed', 'level', 'home_z', 'mesh', 'heat_nozzle', 'prime'],
  current: 4,
  details: { heat_bed: '60', load: 'slot5', heat_nozzle: '250' },
}

describe('startStages', () => {
  it('marks the stages done, the current one, and the ones to come, with what each heats to or loads', () => {
    const stages = startStages(STATUS, 'printing')
    expect(stages?.map((s) => [s.name, s.state])).toEqual([
      ['homing', 'done'],
      ['load', 'done'],
      ['clean_nozzle', 'done'],
      ['heat_bed', 'done'],
      ['level', 'now'],
      ['home_z', 'next'],
      ['mesh', 'next'],
      ['heat_nozzle', 'next'],
      ['prime', 'next'],
    ])
    expect(stages?.find((s) => s.name === 'heat_bed')?.detail).toEqual({ kind: 'temp', temp: 60 })
    expect(stages?.find((s) => s.name === 'load')?.detail).toEqual({ kind: 'slot', slot: 5 })
    expect(stages?.find((s) => s.name === 'heat_nozzle')?.detail).toEqual({ kind: 'temp', temp: 250 })
    // The mesh says which once it starts.
    expect(stages?.find((s) => s.name === 'mesh')?.detail).toBeNull()
  })

  it('tells a saved mesh from a fresh adaptive one', () => {
    const at = (profile: string) =>
      startStages({ ...STATUS, current: 6, details: { mesh: profile } }, 'printing')?.find((s) => s.name === 'mesh')?.detail
    expect(at('')).toEqual({ kind: 'mesh', profile: '' })
    expect(at('cold "PEI" plate')).toEqual({ kind: 'mesh', profile: 'cold "PEI" plate' })
  })

  it('lists the plan before the first stage starts, and keeps the list through a pause', () => {
    expect(startStages({ ...STATUS, current: -1 }, 'printing')?.every((s) => s.state === 'next')).toBe(true)
    expect(startStages(STATUS, 'paused')?.[4].state).toBe('now')
  })

  it('shows nothing without a start under way', () => {
    expect(startStages({ stages: [], current: -1, details: {} }, 'printing')).toBeNull()
    expect(startStages(undefined, 'printing')).toBeNull()
    for (const state of ['standby', 'complete', 'cancelled', 'error', undefined]) expect(startStages(STATUS, state)).toBeNull()
  })

  it('ignores details it cannot read', () => {
    const stages = startStages({ ...STATUS, details: { heat_bed: 'hot', load: 'external', heat_nozzle: 0 } }, 'printing')
    expect(stages?.map((s) => s.detail)).toEqual(Array(STATUS.stages.length).fill(null))
  })
})
