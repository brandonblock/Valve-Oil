// A print scheduled to start later (Valve Oil's vo_print_schedule), from the print dialog's Later. The printer holds one
// schedule at a time and, at its time, saves the dialog's Box slots, sends its VO_PRINT_CHOICE, and starts the file, as
// Start does now. A schedule dropped without the operator cancelling it leaves a notice saying why, until dismissed.
// Nothing here touches Moonraker, so tests import it directly.
import { gcode } from '../components/control/gcode'
import { isRecord } from '../lib/json'
import { printChoiceWords, quoted, type PrintChoice } from './print-choice'

export const PRINT_SCHEDULE_OBJECT = 'vo_print_schedule'
/** How far ahead a print may be scheduled, as Klipper's MAX_AHEAD. */
export const SCHEDULE_MAX_AHEAD_MS = 7 * 24 * 3600 * 1000

export type PrintSchedule = { file: string; at: number }
export type ScheduleNoticeReason = 'print_started' | 'missed' | 'failed'
export type ScheduleNotice = { file: string; at: number; reason: ScheduleNoticeReason; message: string }

/** The scheduled print from vo_print_schedule's status, with its time in epoch seconds, or null without one. */
export function printSchedule(status: unknown): PrintSchedule | null {
  if (!isRecord(status) || typeof status.file !== 'string' || !status.file || typeof status.at !== 'number') return null
  return { file: status.file, at: status.at }
}

const REASONS: readonly string[] = ['print_started', 'missed', 'failed']

/** The notice of a schedule the printer dropped, or null without one. */
export function scheduleNotice(status: unknown): ScheduleNotice | null {
  const n = isRecord(status) ? status.notice : null
  if (!isRecord(n) || typeof n.file !== 'string' || typeof n.at !== 'number' || typeof n.reason !== 'string' || !REASONS.includes(n.reason)) return null
  return { file: n.file, at: n.at, reason: n.reason as ScheduleNoticeReason, message: typeof n.message === 'string' ? n.message : '' }
}

/**
 * VO_PRINT_SCHEDULE for `filename` at `atMs` (epoch milliseconds), with each tool's Box slot as sourceSlots gives them
 * and the print dialog's choices that differ from the printer's settings, as printChoiceCommand sends them.
 */
export function printScheduleCommand(filename: string, atMs: number, slots: [number, number][], chosen: PrintChoice, defaults: PrintChoice) {
  const words = [`FILE=${quoted(filename)}`, gcode`AT=${Math.round(atMs / 1000)}`]
  if (slots.length) words.push(`SLOTS=${slots.map(([tool, slot]) => gcode`${tool}:${slot}`).join(',')}`)
  return `VO_PRINT_SCHEDULE ${[...words, ...printChoiceWords(chosen, defaults)].join(' ')}`
}

export const PRINT_SCHEDULE_CANCEL = 'VO_PRINT_SCHEDULE CANCEL=1'
export const PRINT_SCHEDULE_DISMISS = 'VO_PRINT_SCHEDULE DISMISS=1'

const pad = (n: number) => String(n).padStart(2, '0')
/** A date input's value (YYYY-MM-DD) for epoch milliseconds, in the browser's time zone. */
export const dateInputValue = (ms: number) => {
  const d = new Date(ms)
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}
/** A time input's value (HH:MM) for epoch milliseconds, in the browser's time zone. */
export const timeInputValue = (ms: number) => {
  const d = new Date(ms)
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/** Epoch milliseconds for a date input's and a time input's values, in the browser's time zone, or null for none. */
export function scheduleAt(date: string, time: string): number | null {
  const d = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date)
  const t = /^(\d{2}):(\d{2})/.exec(time)
  if (!d || !t) return null
  const at = new Date(Number(d[1]), Number(d[2]) - 1, Number(d[3]), Number(t[1]), Number(t[2]))
  return Number.isNaN(at.getTime()) ? null : at.getTime()
}

/** The time Later starts on: the next whole hour from `nowMs`. */
export function defaultScheduleAt(nowMs: number) {
  const d = new Date(nowMs)
  d.setMinutes(0, 0, 0)
  d.setHours(d.getHours() + 1)
  return d.getTime()
}

/** Whether Klipper takes a print scheduled for `atMs`: later than now, and no more than 7 days ahead. */
export const scheduleAtOk = (atMs: number | null, nowMs: number): atMs is number => atMs != null && atMs > nowMs && atMs <= nowMs + SCHEDULE_MAX_AHEAD_MS

/** The date input's range: from today to 7 days ahead. */
export const scheduleDateRange = (nowMs: number) => ({ min: dateInputValue(nowMs), max: dateInputValue(nowMs + SCHEDULE_MAX_AHEAD_MS) })
