import { describe, expect, it } from 'vitest'
import { parseTimeZone, zoneClock, zoneGroups, zoneLabel } from './time-zone'

describe('parseTimeZone', () => {
  it('reads the zone, where it came from, and the zones', () => {
    expect(parseTimeZone({ zone: 'America/Chicago', source: 'lookup', zones: ['America/Chicago', 7, '', 'Etc/UTC'] })).toEqual({
      zone: 'America/Chicago',
      source: 'lookup',
      zones: ['America/Chicago', 'Etc/UTC'],
    })
    expect(parseTimeZone({ zone: 'Etc/UTC', source: 'guess', zones: [] })?.source).toBeNull()
  })

  it('is no answer without a zone or a list', () => {
    expect(parseTimeZone({ zone: 'America/Chicago' })).toBeNull()
    expect(parseTimeZone({ zones: [] })).toBeNull()
    expect(parseTimeZone(null)).toBeNull()
  })
})

describe('zoneGroups', () => {
  it('groups by region with UTC last', () => {
    const groups = zoneGroups(['America/Argentina/Buenos_Aires', 'America/Chicago', 'Europe/Berlin', 'Etc/UTC'], 'Etc/UTC')
    expect(groups).toEqual([
      { region: 'America', zones: ['America/Argentina/Buenos_Aires', 'America/Chicago'] },
      { region: 'Europe', zones: ['Europe/Berlin'] },
      { region: 'UTC', zones: ['Etc/UTC'] },
    ])
  })

  it('lists the printer’s zone when the list leaves it out', () => {
    expect(zoneGroups(['Europe/Berlin'], 'Asia/Kolkata').map((g) => g.region)).toEqual(['Europe', 'Asia', 'UTC'])
  })
})

describe('labels and clocks', () => {
  it('shows names without underscores and UTC plainly', () => {
    expect(zoneLabel('America/New_York')).toBe('America/New York')
    expect(zoneLabel('Etc/UTC')).toBe('UTC')
  })

  it('reads the time in the zone on a 24-hour clock', () => {
    const at = new Date(Date.UTC(2026, 11, 7, 20, 32))
    expect(zoneClock('America/Chicago', 'en-GB', at)).toBe('14:32')
    expect(zoneClock('Etc/UTC', 'en-GB', at)).toBe('20:32')
    expect(zoneClock('Nowhere/Here', 'en-GB', at)).toBeNull()
  })
})
