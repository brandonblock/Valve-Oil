// Notifications (vo-services notify at /vo-notify/api): the services set up to get messages about the printer, and
// Apprise's services with the fields their addresses are made of. An address holds the service's token or password, so
// the printer never sends one back whole.

/** The events a destination picks, in the order the form shows them. */
export const NOTIFY_EVENTS = ['attention', 'finished', 'failed', 'started', 'cancelled', 'resumed'] as const
export type NotifyEvent = (typeof NOTIFY_EVENTS)[number]
export const DEFAULT_EVENTS: NotifyEvent[] = ['attention', 'finished', 'failed']

export type Destination = {
  id: number
  name: string
  service: string
  takes_photo: boolean
  /** The address with its secrets masked. */
  address: string
  events: NotifyEvent[]
  photo: boolean
  /** How the last message went since the service started. */
  last: { at: string; error: string | null } | null
}

export type ServiceField = { id: string; name: string; required: boolean; list: boolean }

/** One of Apprise's services. Its names are Apprise's own, in English. */
export type NotifyService = {
  /** The address's scheme. */
  id: string
  /** The scheme for a connection without encryption, where the service has both. */
  plain: string | null
  name: string
  /** Apprise's page on setting the service up. */
  guide: string
  photo: boolean
  /** The service hands out a web link, such as a webhook, that Apprise takes as it is. */
  link: boolean
  fields: ServiceField[]
  /** The addresses the fields make, such as `{schema}://{bot_token}/{targets}`. */
  formats: string[]
}

export type FieldValues = Record<string, string>

const PLACEHOLDER = /{(\w+)}/g
const placeholders = (format: string) => [...format.matchAll(PLACEHOLDER)].map((m) => m[1]).filter((name) => name !== 'schema')

const filled = (values: FieldValues) => Object.keys(values).filter((id) => values[id].trim())

/**
 * The fields still needed: those of the format that needs the fewest more, none once a format has exactly the filled
 * ones, and null when no format has them all.
 */
export function missingFields(service: NotifyService, values: FieldValues): ServiceField[] | null {
  const given = filled(values)
  const missing = service.formats
    .map(placeholders)
    .filter((names) => given.every((id) => names.includes(id)))
    .map((names) => names.filter((id) => !given.includes(id)))
    .sort((a, b) => a.length - b.length)[0]
  return missing ? service.fields.filter((field) => missing.includes(field.id)) : null
}

/** A host as typed or copied from the browser: without `https://` and a slash at its end, and with its port. */
const host = (value: string) => value.trim().replace(/^\w+:\/\//, '').replace(/\/+$/, '')

/** The address the filled fields make, or null while some are missing. */
export function serviceAddress(service: NotifyService, values: FieldValues, encrypted: boolean): string | null {
  const given = filled(values)
  const format = service.formats.find((f) => {
    const names = placeholders(f)
    return names.length === given.length && names.every((name) => given.includes(name))
  })
  if (!format || !given.length) return null
  return format.replace(PLACEHOLDER, (_, name: string) => {
    if (name === 'schema') return encrypted || !service.plain ? service.id : service.plain
    const value = values[name].trim()
    if (name === 'host') return host(value)
    if (service.fields.find((field) => field.id === name)?.list) return value.split(/[\s,]+/).filter(Boolean).map(encodeURIComponent).join('/')
    return encodeURIComponent(value)
  })
}

// Offered first, as most printers' owners use one of these. The rest follow by name.
const COMMON = ['ntfys', 'discord', 'tgram', 'pover', 'mailtos', 'hassios', 'slack', 'signals', 'whatsapp', 'gotifys', 'matrixs', 'workflows']

/** The services whose name has every word of `query`, the common ones first. */
export function findServices(services: NotifyService[], query: string): NotifyService[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  // "E-Mail" and "HomeAssistant" are found by "email" and "home assistant".
  const plain = (s: string) => s.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')
  const rank = (s: NotifyService) => (COMMON.includes(s.id) ? COMMON.indexOf(s.id) : COMMON.length)
  return services
    .filter((s) => words.every((word) => s.name.toLowerCase().includes(word) || plain(s.name).includes(plain(word))))
    .sort((a, b) => rank(a) - rank(b))
}
