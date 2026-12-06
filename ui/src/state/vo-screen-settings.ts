import { VALVE_OIL_UI, useDbItem } from './database'

// The VO screen's own settings, kept in Moonraker's database in Valve Oil UI's namespace so the VO screen and VO UI
// read and write the same values: `vo_screen.brightness`, the backlight in percent, and `vo_screen.sleep_minutes`, how
// long without a touch before the VO screen shows its standby screen between prints, 0 for never. A value missing or
// out of range reads as its default.

export const BRIGHTNESS_KEY = 'vo_screen.brightness'
export const SLEEP_KEY = 'vo_screen.sleep_minutes'
/** The lowest brightness offered, so a setting never leaves the touchscreen too dark to read. */
export const BRIGHTNESS_MIN = 50
export const BRIGHTNESS_DEFAULT = 100
/** Never, then the minutes offered. */
export const SLEEP_CHOICES = [0, 5, 10, 30] as const
export type SleepMinutes = (typeof SLEEP_CHOICES)[number]
export const SLEEP_DEFAULT: SleepMinutes = 10

/** A stored brightness as the VO screen uses it: a whole percent from BRIGHTNESS_MIN to 100. */
export function brightness(value: unknown): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) return BRIGHTNESS_DEFAULT
  return Math.min(100, Math.max(BRIGHTNESS_MIN, Math.round(value)))
}

/** A stored sleep time as the VO screen uses it: one of SLEEP_CHOICES. */
export function sleepMinutes(value: unknown): SleepMinutes {
  return SLEEP_CHOICES.includes(value as SleepMinutes) ? (value as SleepMinutes) : SLEEP_DEFAULT
}

/** The VO screen's brightness and its setter. */
export function useVoScreenBrightness(): [number, (v: number) => Promise<void>, boolean] {
  const [stored, save, loaded] = useDbItem<unknown>(VALVE_OIL_UI, BRIGHTNESS_KEY, BRIGHTNESS_DEFAULT)
  return [brightness(stored), (v: number) => save(brightness(v)), loaded]
}

/** The VO screen's sleep time and its setter. */
export function useVoScreenSleep(): [SleepMinutes, (v: SleepMinutes) => Promise<void>, boolean] {
  const [stored, save, loaded] = useDbItem<unknown>(VALVE_OIL_UI, SLEEP_KEY, SLEEP_DEFAULT)
  return [sleepMinutes(stored), (v: SleepMinutes) => save(sleepMinutes(v)), loaded]
}
