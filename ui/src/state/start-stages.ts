// The print start's stages, as Valve Oil's vo_start_stages reports them: every stage of this start in order, the
// current one, and a detail for some. The start's macros and G-code report them however the print was started, so
// a print started from a slicer, Fluidd, or the touchscreen shows the same.
import { qidiBoxSlotNumber } from '../qidi/qidi-box'

export type StageState = 'done' | 'now' | 'next'

/** What a stage shows beside its name: a heater's target, the Box slot it loads, or the bed mesh it uses. */
export type StageDetail =
  | { kind: 'temp'; temp: number }
  | { kind: 'slot'; slot: number }
  /** A saved mesh by name, or '' for a fresh adaptive mesh. */
  | { kind: 'mesh'; profile: string }

export interface StartStage {
  name: string
  state: StageState
  detail: StageDetail | null
}

// The last stage heats the nozzle to the first layer's temperature and draws the prime line.
const TEMPERATURE_STAGES = new Set(['heat_bed', 'heat_chamber', 'prime'])

function detailOf(name: string, value: unknown): StageDetail | null {
  if (typeof value !== 'string') return null
  if (TEMPERATURE_STAGES.has(name)) {
    const temp = Number(value)
    return Number.isFinite(temp) && temp > 0 ? { kind: 'temp', temp: Math.round(temp) } : null
  }
  if (name === 'load') {
    const slot = qidiBoxSlotNumber(value)
    return slot == null ? null : { kind: 'slot', slot }
  }
  if (name === 'mesh') return { kind: 'mesh', profile: value }
  return null
}

/** The start's stages while a print runs, or null when no start is under way. */
export function startStages(status: unknown, printState: unknown): StartStage[] | null {
  if (printState !== 'printing' && printState !== 'paused') return null
  if (!status || typeof status !== 'object') return null
  const { stages, current, details } = status as { stages?: unknown; current?: unknown; details?: unknown }
  if (!Array.isArray(stages) || !stages.length) return null
  const at = typeof current === 'number' ? current : -1
  const known = details && typeof details === 'object' ? (details as Record<string, unknown>) : {}
  return stages
    .filter((name): name is string => typeof name === 'string')
    .map((name, i) => ({ name, state: i < at ? 'done' : i === at ? 'now' : 'next', detail: detailOf(name, known[name]) }))
}
