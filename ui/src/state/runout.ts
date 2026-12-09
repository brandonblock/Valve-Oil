// A print paused because a QIDI Box slot or the external spool ran out, and the sources it can continue from. Valve
// Oil's vo_box_runout_continue reports the pause and works out the choices, by the material family that ran out. Its
// VO_RUNOUT_CONTINUE saves the chosen slot for the running tool and resumes, so QIDI's resume loads it, and refuses a
// slot it didn't offer. Slot 16 is the external spool.
import { QIDI_BOX_EXTERNAL_SLOT } from '../qidi/qidi-box'

export interface RunoutStatus {
  /** What ran out: a Box slot, or the external spool with a Box connected. */
  source: 'box' | 'external'
  /** The slot that ran out, 16 for the external spool. */
  slot: number
  tool: number
  /** The material family that ran out, or '' when its filament has no type, so every loaded slot is offered. */
  family: string
  /** The slots VO_RUNOUT_CONTINUE takes, in order, 16 for the external spool. */
  choices: number[]
  /** The slot QIDI's automatic reload would pick, already first in choices, or null. */
  suggested: number | null
  /** The slot VO_RUNOUT_CONTINUE is loading, or null. */
  continuing: number | null
  /** Why the last continue didn't load, or ''. */
  error: string
}

const isSlot = (v: unknown): v is number => Number.isInteger(v) && (v as number) >= 0 && (v as number) <= QIDI_BOX_EXTERNAL_SLOT

/** The runout the paused print waits on, from vo_box_runout_continue's status and print_stats.state, or null. */
export function runoutStatus(r: Record<string, unknown> | undefined, printState: unknown): RunoutStatus | null {
  if (printState !== 'paused' || r?.runout !== true || !isSlot(r.runout_slot)) return null
  const slot = r.runout_slot
  return {
    source: r.source === 'external' || slot === QIDI_BOX_EXTERNAL_SLOT ? 'external' : 'box',
    slot,
    tool: Number(r.tool),
    family: typeof r.family === 'string' ? r.family : '',
    choices: Array.isArray(r.choices) ? r.choices.filter(isSlot) : [],
    suggested: isSlot(r.suggested) ? r.suggested : null,
    continuing: isSlot(r.continuing) ? r.continuing : null,
    error: typeof r.error === 'string' ? r.error : '',
  }
}
