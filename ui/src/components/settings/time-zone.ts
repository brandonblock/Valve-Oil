// Settings → General's Time zone: the printer's system time zone from Valve Oil's status service (GET api/time-zone and
// POST api/time-zone in rust/vo-services/src/status/time_zone.rs, which sets it as root with timedatectl). This file
// reads what the service sends, defensively, as src/qidi/vo-status.ts does: a body it doesn't understand is no answer.
// Times elsewhere in Valve Oil UI stay in the browser's zone.
//
// Kept free of the printer store, so its tests don't load src/state/printer.ts.

/** Where the printer's zone came from, while it's still the zone Valve Oil set: the install's lookup of the printer's
 * internet address, a browser's zone saved with an update window, or a pick in Valve Oil UI, on the VO screen, or with
 * `auto-update.sh --timezone`. */
export type TimeZoneSource = 'lookup' | 'browser' | 'operator'

export interface TimeZoneStatus {
  /** The printer's IANA zone, Etc/UTC when it has none. */
  zone: string
  source: TimeZoneSource | null
  /** Every zone the printer knows. */
  zones: string[]
}

export const UTC_ZONE = 'Etc/UTC'
const SOURCES: TimeZoneSource[] = ['lookup', 'browser', 'operator']
const UTC_NAMES = ['Etc/UTC', 'UTC']

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value)

/** The service's body, or null when it isn't one. */
export function parseTimeZone(value: unknown): TimeZoneStatus | null {
  if (!isRecord(value) || typeof value.zone !== 'string' || value.zone === '' || !Array.isArray(value.zones)) return null
  return {
    zone: value.zone,
    source: SOURCES.includes(value.source as TimeZoneSource) ? (value.source as TimeZoneSource) : null,
    zones: value.zones.filter((z): z is string => typeof z === 'string' && z !== ''),
  }
}

const isUtc = (name: string) => UTC_NAMES.includes(name)

/** A zone as the page shows it: `America/New York`, and `UTC` for UTC. */
export const zoneLabel = (name: string): string => (isUtc(name) ? 'UTC' : name.replace(/_/g, ' '))

/** The zones grouped by region, in the order the printer lists them, with UTC last. The printer's own zone is listed
 * even when the list doesn't have it. */
export function zoneGroups(zones: string[], current: string): { region: string; zones: string[] }[] {
  const groups = new Map<string, string[]>()
  const all = zones.includes(current) ? zones : [...zones, current]
  for (const name of all) {
    if (isUtc(name)) continue
    const region = name.includes('/') ? name.slice(0, name.indexOf('/')) : name
    groups.set(region, [...(groups.get(region) ?? []), name])
  }
  return [...[...groups].map(([region, names]) => ({ region, zones: names })), { region: 'UTC', zones: [isUtc(current) ? current : UTC_ZONE] }]
}

/** The time in `zone` at `now`, as `locale` writes it: "14:32" in en-GB. Null when the browser doesn't know the zone. */
export function zoneClock(zone: string, locale: string, now: Date = new Date()): string | null {
  try {
    return new Intl.DateTimeFormat(locale, { timeZone: zone, hour: 'numeric', minute: '2-digit' }).format(now)
  } catch {
    return null
  }
}
