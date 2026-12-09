import { describe, expect, it } from 'vitest'
import { clockPick, parseClock } from './clock'

describe('parseClock', () => {
  it('reads the status service clock block', () => {
    const clock = { hours: 12, follows_zone: true, country: 'US', zone_hours: 12 }
    expect(parseClock({ clock })).toEqual(clock)
    expect(clockPick(clock as never)).toBe('zone')
    expect(parseClock({ clock: { ...clock, country: null } })?.country).toBeNull()
    expect(parseClock({ clock: { ...clock, country: '<b>' } })?.country).toBeNull()
  })

  it('names a picked clock by its hours', () => {
    expect(clockPick({ hours: 24, follows_zone: false, country: 'US', zone_hours: 12 })).toBe('24')
    expect(clockPick({ hours: 12, follows_zone: false, country: 'DE', zone_hours: 24 })).toBe('12')
  })

  it('takes a body it does not understand as no answer', () => {
    for (const value of [null, {}, { clock: null }, { clock: { hours: 13, follows_zone: true, country: null, zone_hours: 24 } },
      { clock: { hours: 24, follows_zone: 'yes', country: null, zone_hours: 24 } }, { clock: { hours: 24, follows_zone: true, country: null } }])
      expect(parseClock(value)).toBeNull()
  })
})
