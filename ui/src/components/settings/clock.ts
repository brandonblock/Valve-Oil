// The printer's 12- or 24-hour clock from Valve Oil's status service (GET and POST api/clock in
// rust/vo-services/src/status/clock.rs), which Valve Oil UI, the VO screen, and Fluidd all show times in. This file
// reads what the service sends, defensively, as src/qidi/vo-status.ts does: a body it doesn't understand is no answer.
//
// Kept free of the printer store, so its tests don't load src/state/printer.ts.

export interface PrinterClock {
  hours: 12 | 24
  /** Whether it follows the printer's time zone, rather than a clock someone picked. */
  follows_zone: boolean
  /** The time zone's country, null for a zone with none, such as UTC. */
  country: string | null
  /** The clock the time zone gives. */
  zone_hours: 12 | 24
}

/** A pick in Settings → General: follow the time zone, or a fixed clock. */
export type ClockPick = 'zone' | '12' | '24'

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value)
const hours = (value: unknown): 12 | 24 | null => (value === 12 || value === 24 ? value : null)

/** The `clock` block of the service's answer, or null when it isn't one. */
export function parseClock(value: unknown): PrinterClock | null {
  const clock = isRecord(value) ? value.clock : null
  if (!isRecord(clock) || typeof clock.follows_zone !== 'boolean') return null
  const shown = hours(clock.hours)
  const zone = hours(clock.zone_hours)
  if (shown == null || zone == null) return null
  const country = typeof clock.country === 'string' && /^[A-Z]{2}$/.test(clock.country) ? clock.country : null
  return { hours: shown, follows_zone: clock.follows_zone, country, zone_hours: zone }
}

/** The pick the clock stands for. */
export const clockPick = (clock: PrinterClock): ClockPick => (clock.follows_zone ? 'zone' : clock.hours === 12 ? '12' : '24')
