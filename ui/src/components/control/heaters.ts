// Heater target limits, as the Fluidd fork sets them ("limit heater targets like QIDI's Fluidd"): QIDI's Klipper
// reports target_min_temp and target_max_temp for each heater, and targets stay within those and the heater's
// min_temp and max_temp. The nozzle, bed, and chamber also stay within the temperatures QIDI advertises for the
// printer, which sit below max_temp to leave room for overshoot. A QIDI Box heater is further limited to the lowest
// Box temperature limit among the filaments loaded in that Box; when that is 0 the target is locked, though a Box
// already heating can still be turned off.

import { encodeGcodeParamValue, gcode } from './gcode'
import { t } from '../../i18n'
import { prettyName } from '../../lib/format'

export type HeaterConfig = { min_temp?: number; max_temp?: number; target_min_temp?: number; target_max_temp?: number }

export type TargetRange = { min: number; max: number; locked: boolean }

/** The targets a heater accepts besides 0 (off). `limit` is the advertised maximum, or a Box heater's filament limit. */
export function targetRange(config: HeaterConfig | undefined, limit: number | null = null, target = 0): TargetRange {
  const minTemp = config?.min_temp ?? 0
  const maxTemp = config?.max_temp ?? 500
  const configTargetMax = config?.target_max_temp
  const targetMax = limit != null ? Math.min(limit, configTargetMax ?? limit) : configTargetMax
  const min = Math.max(minTemp, config?.target_min_temp ?? minTemp)
  const max = Math.min(maxTemp, targetMax ?? maxTemp)
  return { min, max, locked: targetMax === 0 && !target }
}

// The printer profile's variable holding each heater's advertised maximum. Klipper's configfile reports a macro's
// variables as the text written in the config.
const ADVERTISED_MAX: Record<string, string> = {
  extruder: 'variable_advertised_nozzle_max_temp',
  heater_bed: 'variable_advertised_bed_max_temp',
  'heater_generic chamber': 'variable_advertised_chamber_max_temp',
}

/** The highest target QIDI advertises for a heater on this printer, or null when the printer profile doesn't say. */
export function advertisedMax(settings: Record<string, Record<string, unknown>>, obj: string): number | null {
  const key = ADVERTISED_MAX[obj.toLowerCase()]
  const v = key ? Number(settings['gcode_macro _vo_printer']?.[key]) : NaN
  return v > 0 ? v : null
}

/**
 * Where a heater's − and + go from `target`, or null when that button does nothing. They step through stops: off (0),
 * the lowest target the heater accepts, every multiple of `step` above that and below the highest, and the highest. A
 * target between stops, as a macro may set, goes to the next stop each way, so 66 with a step of 5 and a highest of 68
 * goes to 65 or 68. + from off goes to `start`, kept within the range. A locked heater can only be turned off. The VO
 * screen steps the same way.
 */
export function targetSteps(target: number, range: TargetRange, step: number, start: number): { down: number | null; up: number | null } {
  const cur = Math.round(target)
  const s = Math.max(1, Math.round(step))
  const lo = Math.max(0, Math.ceil(range.min))
  const hi = Math.floor(range.max)
  const open = !range.locked && hi > 0 && hi >= lo
  let down: number | null
  if (cur <= 0) down = null
  else if (!open || cur <= lo) down = 0
  else if (cur > hi) down = hi
  else down = Math.max(lo, (Math.ceil(cur / s) - 1) * s)
  let up: number | null
  if (!open || cur >= hi) up = null
  else if (cur <= 0) up = Math.min(hi, Math.max(lo, 1, Math.round(start)))
  else if (cur < lo) up = lo
  else up = Math.min(hi, (Math.floor(cur / s) + 1) * s)
  return { down, up }
}

/** Why a target can't be set, or null when it can. 0 always turns the heater off. */
export function targetError(value: number, range: TargetRange): string | null {
  if (!Number.isFinite(value)) return t('control.heaters.enter_number')
  if (value === 0) return null
  if (range.locked || range.max <= 0) return t('control.heaters.locked')
  if (value < range.min) return t('control.heaters.at_least', { min: range.min })
  if (value > range.max) return t('control.heaters.at_most', { max: range.max })
  return null
}

/** A heater's name as SET_HEATER_TEMPERATURE and the calibrations take it, quoted when it needs to be. */
export const heaterParam = (obj: string) => encodeGcodeParamValue(obj.replace(/^heater_generic /, ''))

/** Sets a heater's target; 0 turns it off. */
export const heaterGcode = (obj: string, target: number) => gcode`SET_HEATER_TEMPERATURE HEATER=${heaterParam(obj)} TARGET=${target}`

/** The Box number of a QIDI Box heater object, or null. */
export function boxHeaterNumber(obj: string): number | null {
  const m = /^heater_generic heater_box(\d+)$/.exec(obj)
  return m ? Number(m[1]) : null
}

/** A heater's name as people know it: Nozzle, Bed, Chamber, Box 1 (or `boxLabel`'s name for a Box heater). */
export function heaterLabel(obj: string, boxLabel = (n: number) => t('app.heaters.box', { n })) {
  if (obj === 'extruder') return t('app.heaters.nozzle')
  if (obj === 'heater_bed') return t('app.heaters.bed')
  const n = boxHeaterNumber(obj)
  return n != null ? boxLabel(n) : prettyName(obj)
}
