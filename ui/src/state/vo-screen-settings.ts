import { VALVE_OIL_UI, useDbItem } from './database'

// The VO screen's own settings, kept in Moonraker's database in Valve Oil UI's namespace so the VO screen and VO UI
// read and write the same values: `vo_screen.brightness`, the backlight in percent, `vo_screen.sleep_minutes`, how
// long without a touch before the VO screen shows its screensaver, 0 for never, `vo_screen.sleep_during_print`, whether
// it may sleep while a print is active, `vo_screen.screensaver`, which one, and `vo_screen.caselight_sleep`, whether
// sleeping turns `output_pin caselight` off. A value missing or out of range reads as its default.

export const BRIGHTNESS_KEY = 'vo_screen.brightness'
export const SLEEP_KEY = 'vo_screen.sleep_minutes'
export const SLEEP_DURING_PRINT_KEY = 'vo_screen.sleep_during_print'
export const SCREENSAVER_KEY = 'vo_screen.screensaver'
export const CASELIGHT_SLEEP_KEY = 'vo_screen.caselight_sleep'
/** The lowest brightness offered, so a setting never leaves the touchscreen too dark to read. */
export const BRIGHTNESS_MIN = 50
export const BRIGHTNESS_DEFAULT = 100
/** Never, then the minutes offered. */
export const SLEEP_CHOICES = [0, 5, 10, 30] as const
export type SleepMinutes = (typeof SLEEP_CHOICES)[number]
export const SLEEP_DEFAULT: SleepMinutes = 10
export const SLEEP_DURING_PRINT_DEFAULT = false
export const CASELIGHT_SLEEP_DEFAULT = true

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

/** Whether the VO screen may sleep while a print is active. */
export function sleepDuringPrint(value: unknown): boolean {
  return typeof value === 'boolean' ? value : SLEEP_DURING_PRINT_DEFAULT
}

/** A stored screensaver as the VO screen uses it: one of SCREENSAVERS. */
export function screensaver(value: unknown): Screensaver {
  return SCREENSAVERS.includes(value as Screensaver) ? (value as Screensaver) : SCREENSAVER_DEFAULT
}

/** Whether sleeping turns `output_pin caselight` off (and restores it on wake). */
export function caselightSleep(value: unknown): boolean {
  return typeof value === 'boolean' ? value : CASELIGHT_SLEEP_DEFAULT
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

/** Whether the VO screen may sleep during prints and its setter. */
export function useVoScreenSleepDuringPrint(): [boolean, (v: boolean) => Promise<void>, boolean] {
  const [stored, save, loaded] = useDbItem<unknown>(VALVE_OIL_UI, SLEEP_DURING_PRINT_KEY, SLEEP_DURING_PRINT_DEFAULT)
  return [sleepDuringPrint(stored), (v: boolean) => save(sleepDuringPrint(v)), loaded]
}

/** The VO screen's screensaver and its setter. */
export function useVoScreenSaver(): [Screensaver, (v: Screensaver) => Promise<void>, boolean] {
  const [stored, save, loaded] = useDbItem<unknown>(VALVE_OIL_UI, SCREENSAVER_KEY, SCREENSAVER_DEFAULT)
  return [screensaver(stored), (v: Screensaver) => save(screensaver(v)), loaded]
}

/** Whether sleeping turns `output_pin caselight` off and its setter. */
export function useVoScreenCaselightSleep(): [boolean, (v: boolean) => Promise<void>, boolean] {
  const [stored, save, loaded] = useDbItem<unknown>(VALVE_OIL_UI, CASELIGHT_SLEEP_KEY, CASELIGHT_SLEEP_DEFAULT)
  return [caselightSleep(stored), (v: boolean) => save(caselightSleep(v)), loaded]
}
