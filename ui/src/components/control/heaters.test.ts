import { describe, it, expect } from 'vitest'
import { targetError, targetRange, targetSteps } from './heaters'

describe('targetRange', () => {
  it('keeps the nozzle within max_temp when QIDI reports a looser target_max_temp', () => {
    expect(targetRange({ min_temp: 0, max_temp: 375, target_min_temp: 0, target_max_temp: 999 })).toEqual({ min: 0, max: 375, locked: false })
  })

  it('limits a Box heater to target_max_temp', () => {
    expect(targetRange({ min_temp: -100, max_temp: 100, target_min_temp: 0, target_max_temp: 65 }).max).toBe(65)
  })

  it('narrows a Box heater to its loaded filament limit', () => {
    expect(targetRange({ max_temp: 100, target_max_temp: 65 }, 50).max).toBe(50)
  })

  it('locks a Box heater whose filament forbids heating, unless it is already heating', () => {
    expect(targetRange({ max_temp: 100, target_max_temp: 65 }, 0).locked).toBe(true)
    expect(targetRange({ max_temp: 100, target_max_temp: 65 }, 0, 40).locked).toBe(false)
  })

  it('raises the minimum to target_min_temp', () => {
    expect(targetRange({ min_temp: 0, max_temp: 300, target_min_temp: 40 }).min).toBe(40)
  })
})

describe('targetError', () => {
  const range = { min: 40, max: 65, locked: false }
  it('always allows 0 to turn the heater off', () => {
    expect(targetError(0, range)).toBeNull()
    expect(targetError(0, { ...range, locked: true })).toBeNull()
  })
  it('refuses targets outside the range', () => {
    expect(targetError(30, range)).not.toBeNull()
    expect(targetError(70, range)).not.toBeNull()
    expect(targetError(50, range)).toBeNull()
  })
  it('refuses any target while locked', () => {
    expect(targetError(50, { ...range, locked: true })).not.toBeNull()
  })
})

describe('targetSteps', () => {
  const chamber = { min: 30, max: 68, locked: false }
  const nozzle = { min: 0, max: 350, locked: false }
  const steps = (target: number, range = chamber, step = 5, start = 40) => targetSteps(target, range, step, start)

  it('steps a chamber up to its highest target and back onto the grid', () => {
    expect(steps(65)).toEqual({ down: 60, up: 68 })
    expect(steps(68)).toEqual({ down: 65, up: null })
  })

  it('takes a target between stops to the next stop each way', () => {
    expect(steps(66)).toEqual({ down: 65, up: 68 })
  })

  it('turns a heater at its lowest target off', () => {
    expect(steps(30)).toEqual({ down: 0, up: 35 })
  })

  it('starts a heater that is off at its usual target, within the range', () => {
    expect(steps(0)).toEqual({ down: null, up: 40 })
    expect(steps(0, chamber, 5, 20).up).toBe(30)
    expect(steps(0, chamber, 5, 90).up).toBe(68)
  })

  it('steps a nozzle whose lowest target is off', () => {
    expect(steps(345, nozzle, 5, 200)).toEqual({ down: 340, up: 350 })
    expect(steps(5, nozzle, 5, 200)).toEqual({ down: 0, up: 10 })
    expect(steps(0, nozzle, 5, 200)).toEqual({ down: null, up: 200 })
  })

  it('steps from a lowest target off the grid to the next multiple', () => {
    expect(steps(33, { min: 33, max: 68, locked: false })).toEqual({ down: 0, up: 35 })
    expect(steps(36, { min: 33, max: 68, locked: false })).toEqual({ down: 35, up: 40 })
  })

  it('steps by 1', () => {
    expect(steps(65, chamber, 1)).toEqual({ down: 64, up: 66 })
    expect(steps(67, chamber, 1)).toEqual({ down: 66, up: 68 })
    expect(steps(31, chamber, 1)).toEqual({ down: 30, up: 32 })
  })

  it('does nothing with a locked heater that is off, and turns one already heating off', () => {
    const locked = { min: 0, max: 0, locked: true }
    expect(steps(0, locked)).toEqual({ down: null, up: null })
    expect(steps(40, { min: 0, max: 0, locked: false })).toEqual({ down: 0, up: null })
  })

  it('brings a target above a Box filament limit down to the limit', () => {
    const range = targetRange({ max_temp: 100, target_max_temp: 65 }, 50, 60)
    expect(steps(60, range)).toEqual({ down: 50, up: null })
    expect(steps(50, range)).toEqual({ down: 45, up: null })
  })

  it('goes up to the lowest target from below it', () => {
    expect(steps(20)).toEqual({ down: 0, up: 30 })
  })
})
