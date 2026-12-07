import { VALVE_OIL_UI, useDbItem } from './database'

// The VO screen's own settings, kept in Moonraker's database in Valve Oil UI's namespace so the VO screen and VO UI
// read and write the same values: `vo_screen.brightness`, the backlight in percent, `vo_screen.sleep_minutes`, how
// long without a touch before the VO screen shows its screensaver between prints, 0 for never, and
// `vo_screen.screensaver`, which one. A value missing or out of range reads as its default.

export const BRIGHTNESS_KEY = 'vo_screen.brightness'
export const SLEEP_KEY = 'vo_screen.sleep_minutes'
export const SCREENSAVER_KEY = 'vo_screen.screensaver'
/** The lowest brightness offered, so a setting never leaves the touchscreen too dark to read. */
export const BRIGHTNESS_MIN = 50
export const BRIGHTNESS_DEFAULT = 100
/** Never, then the minutes offered. */
export const SLEEP_CHOICES = [0, 5, 10, 30] as const
export type SleepMinutes = (typeof SLEEP_CHOICES)[number]
export const SLEEP_DEFAULT: SleepMinutes = 10

/** What the VO screen shows once it sleeps: the backlight off, the clock, or one of the moving ones. */
export const SCREENSAVERS = ['off', 'clock', 'logo', 'gallery', 'spools', 'stats', 'rain'] as const
export type Screensaver = (typeof SCREENSAVERS)[number]
export const SCREENSAVER_DEFAULT: Screensaver = 'clock'

/** A stored brightness as the VO screen uses it: a whole percent from BRIGHTNESS_MIN to 100. */
export function brightness(value: unknown): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) return BRIGHTNESS_DEFAULT
  return Math.min(100, Math.max(BRIGHTNESS_MIN, Math.round(value)))
}

/** A stored sleep time as the VO screen uses it: one of SLEEP_CHOICES. */
export function sleepMinutes(value: unknown): SleepMinutes {
  return SLEEP_CHOICES.includes(value as SleepMinutes) ? (value as SleepMinutes) : SLEEP_DEFAULT
}

/** A stored screensaver as the VO screen uses it: one of SCREENSAVERS. */
export function screensaver(value: unknown): Screensaver {
  return SCREENSAVERS.includes(value as Screensaver) ? (value as Screensaver) : SCREENSAVER_DEFAULT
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

/** The VO screen's screensaver and its setter. */
export function useVoScreenSaver(): [Screensaver, (v: Screensaver) => Promise<void>, boolean] {
  const [stored, save, loaded] = useDbItem<unknown>(VALVE_OIL_UI, SCREENSAVER_KEY, SCREENSAVER_DEFAULT)
  return [screensaver(stored), (v: Screensaver) => save(screensaver(v)), loaded]
}
