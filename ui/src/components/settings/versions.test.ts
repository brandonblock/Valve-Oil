import { describe, expect, it } from 'vitest'
import { klipperVersion, moonrakerVersion } from './versions'

describe('versions', () => {
  it("names QIDI's Klipper, which reports no version", () => {
    // The Plus 5 on QIDI's Klipper, and the Smart 5 on Valve Oil's, on 2026-12-09.
    expect(klipperVersion({ software_version: '?', klipper_path: '/home/qidi/klipper' })).toBe('qidi')
    expect(klipperVersion({ software_version: 'v0.14.0-valve-oil-26.12.06.1', klipper_path: '/home/qidi/vo-klipper' })).toBe('v0.14.0-valve-oil-26.12.06.1')
    expect(klipperVersion({ software_version: '?', klipper_path: '/home/qidi/vo-klipper' })).toBeUndefined()
    expect(klipperVersion({})).toBeUndefined()
  })

  it("gives Moonraker's API version when it reports none", () => {
    expect(moonrakerVersion({ moonraker_version: '?', api_version_string: '1.4.0' })).toBe('API 1.4.0')
    expect(moonrakerVersion({ moonraker_version: 'v0.9.3-41-g1a2b3c4', api_version_string: '1.5.0' })).toBe('v0.9.3-41-g1a2b3c4')
    expect(moonrakerVersion({ moonraker_version: '?' })).toBeUndefined()
  })
})
