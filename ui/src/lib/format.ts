import { dateTimeFormat, locale, t } from '../i18n'

export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds == null || !isFinite(seconds) || seconds < 0) return '—'
  const s = Math.round(seconds)
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  if (h > 0) return t('common.time.hours_minutes', { h, mm: String(m).padStart(2, '0') })
  if (m > 0) return t('common.time.minutes', { m })
  return t('common.time.seconds', { s })
}

export function fmtEta(remainingSeconds: number | null | undefined): string {
  if (remainingSeconds == null || !isFinite(remainingSeconds)) return '—'
  return dateTimeFormat({ hour: 'numeric', minute: '2-digit' }).format(Date.now() + remainingSeconds * 1000)
}

/** A whole hour of the day in the printer's clock: 10 PM on a 12-hour clock, 22:00 on a 24-hour one. */
export function fmtHour(hour: number): string {
  const at = new Date(2000, 0, 1, hour)
  const twelve = /^h1[12]$/.test(dateTimeFormat({ hour: 'numeric' }).resolvedOptions().hourCycle ?? '')
  return dateTimeFormat(twelve ? { hour: 'numeric' } : { hour: '2-digit', minute: '2-digit' }).format(at)
}

/** A date and time from epoch milliseconds, in the locale's medium date and short time. */
export const fmtDateTime = (ms: number) => new Date(ms).toLocaleString(locale(), { dateStyle: 'medium', timeStyle: 'short' })
/** A day and time from epoch seconds, such as a scheduled print's start: Dec 21, 3:00 PM, in the printer's clock. */
export const fmtDayTime = (epochSeconds: number) => dateTimeFormat({ month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }).format(epochSeconds * 1000)
/** A time from epoch milliseconds, in the locale's short time. */
export const fmtTime = (ms: number) => new Date(ms).toLocaleTimeString(locale(), { timeStyle: 'short' })

/** A file or disk size: bytes, whole KB, then MB and GB to one decimal. */
export function fmtSize(bytes: number | null | undefined): string {
  if (bytes == null || !Number.isFinite(bytes)) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(0)} KB`
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`
}

const trim = (n: number, digits: number) => String(Number(n.toFixed(digits)))

/** Millimetres, as Fluidd's getReadableLengthString: mm, then m, then km when asked. */
export function fmtLength(mm: number | null | undefined, km = false): string {
  if (mm == null || !isFinite(mm)) return '—'
  if (km && Math.abs(mm) >= 1e6) return `${trim(mm / 1e6, 2)} km`
  if (Math.abs(mm) >= 1000) return `${trim(mm / 1000, 2)} m`
  return `${trim(mm, 1)} mm`
}

/** Grams, then kilograms. */
export function fmtWeight(g: number | null | undefined): string {
  if (g == null || !isFinite(g)) return '—'
  if (Math.abs(g) >= 1000) return `${trim(g / 1000, 2)} kg`
  return `${trim(g, 1)} g`
}

export function fmtAgo(epochSeconds: number): string {
  const d = Date.now() / 1000 - epochSeconds
  if (d < 90) return t('common.time.just_now')
  if (d < 3600) return t('common.time.minutes_ago', { m: Math.round(d / 60) })
  if (d < 86400) return t('common.time.hours_ago', { h: Math.round(d / 3600) })
  if (d < 86400 * 14) return t('common.time.days_ago', { count: Math.round(d / 86400) })
  return dateTimeFormat().format(epochSeconds * 1000)
}

/** Name without directories and without .gcode / .gcode.3mf. */
export function displayName(path: string): string {
  const base = path.split('/').pop() ?? path
  return base.replace(/\.gcode(\.3mf)?$/i, '')
}

/** A Klipper object's name in sentence case, keeping words in capitals: "heater_generic chamber" -> "Chamber". */
export function prettyName(obj: string): string {
  const name = obj.includes(' ') ? obj.slice(obj.indexOf(' ') + 1) : obj
  // QIDI's chamber heater and sensor, named in the language shown like the nozzle and bed.
  if (name.toLowerCase() === 'chamber') return t('common.chamber')
  return name
    .split(/[_\s]+/)
    .filter(Boolean)
    .map((w, i) => (w.length > 1 && w === w.toUpperCase() ? w : i === 0 ? w[0].toUpperCase() + w.slice(1).toLowerCase() : w.toLowerCase()))
    .join(' ')
}

/** A Klipper mcu object's name for people: mcu → Mainboard, mcu THR → THR, mcu mcu_box1 → Box 1. */
export function mcuLabel(obj: string) {
  if (obj === 'mcu') return t('app.health.mainboard')
  const n = obj.slice(4)
  const box = /^mcu_box(\d+)$/i.exec(n)
  if (box) return t('app.heaters.box', { n: box[1] })
  return n.toUpperCase() === n ? n : prettyName(obj)
}
