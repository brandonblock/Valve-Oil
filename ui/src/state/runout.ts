// A print paused because a QIDI Box slot or the external spool ran out, and the sources it can continue from. Valve
// Oil's vo_box_runout_continue reports the pause and works out the choices, by the material family that ran out. Its
// VO_RUNOUT_CONTINUE saves the chosen slot for the running tool and resumes, so QIDI's resume loads it, and refuses a
// slot it didn't offer. Slot 16 is the external spool. A pause QIDI's Box causes when it can't feed a slot (a tangled
// or stuck spool, QDE_004_013) counts as a runout of that slot, with cause 'tangled'. A print whose file uses a tool with
// no slot on the printer, such as T4 with one Box, waits for one the same way, with cause 'no_slot'.
import { QIDI_BOX_EXTERNAL_SLOT } from '../qidi/qidi-box'
import type { BoxState } from './box-model'

export interface RunoutStatus {
  /** What ran out: a Box slot, or the external spool with a Box connected. */
  source: 'box' | 'external'
  /** Why the print paused: the slot ran out, the Box couldn't feed it, as from a tangled spool, or the tool has none. */
  cause: 'runout' | 'tangled' | 'no_slot'
  /** The slot that ran out, 16 for the external spool, or the one no Box has for 'no_slot'. */
  slot: number
  tool: number
  /** The material family that ran out, or '' when its filament has no type, so every loaded slot is offered. For
   * 'no_slot' it's the file's for the tool. */
  family: string
  /** The color the file has for the tool, for 'no_slot', or ''. */
  color: string
  /** The slots VO_RUNOUT_CONTINUE takes, in order, 16 for the external spool. */
  choices: number[]
  /** The slot the runout setting (vo_box_runout) would pick, already first in choices, or null. */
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
  const cause = r.cause === 'tangled' || r.cause === 'no_slot' ? r.cause : 'runout'
  return {
    source: cause !== 'no_slot' && (r.source === 'external' || slot === QIDI_BOX_EXTERNAL_SLOT) ? 'external' : 'box',
    cause,
    slot,
    tool: Number(r.tool),
    family: typeof r.family === 'string' ? r.family : '',
    color: typeof r.color === 'string' ? r.color : '',
    choices: Array.isArray(r.choices) ? r.choices.filter(isSlot) : [],
    suggested: isSlot(r.suggested) ? r.suggested : null,
    continuing: isSlot(r.continuing) ? r.continuing : null,
    error: typeof r.error === 'string' ? r.error : '',
  }
}

/** Box slots marked Tangled, as vo_box_runout_continue reports them. */
export function tangledSlots(r: Record<string, unknown> | undefined): number[] {
  return Array.isArray(r?.tangled) ? r.tangled.filter((n): n is number => isSlot(n) && n !== QIDI_BOX_EXTERNAL_SLOT) : []
}

/**
 * The slot the print's Resume carries on from: the running tool's slot now, or the slot that ran out when QIDI hasn't
 * recorded one. A Box load during the pause moves the tool to the slot it loaded.
 */
export function resumeSlot(runout: RunoutStatus, toolMap: Record<number, number>) {
  const slot = toolMap[runout.tool]
  return isSlot(slot) ? slot : runout.slot
}

export type ResumeBox = Pick<BoxState, 'slots' | 'toolMap' | 'loadedSlot' | 'toolheadFilament'>

/**
 * Whether the print's Resume can still help. After an external spool runout Resume is how the print carries on. After a
 * Box slot runout it reloads the tool's slot: when a Box load during the pause moved the tool to another slot, once that
 * slot is loaded at the toolhead, and otherwise when the slot that ran out has filament at its inlet and isn't already
 * offered as a new spool. A tool with no slot has nothing to resume from until the operator chooses one.
 */
export function retryOffered(runout: RunoutStatus, box: ResumeBox) {
  if (runout.cause === 'no_slot') return false
  if (runout.source === 'external') return true
  const from = resumeSlot(runout, box.toolMap)
  if (from !== runout.slot) return box.loadedSlot === from && box.toolheadFilament === true
  const present = !!box.slots.find((s) => s.index === runout.slot)?.present
  return present && !runout.choices.includes(runout.slot)
}

/** A slot's saved backup order and the slots it can take, as Klipper reports them. */
export function backupSource(r: Record<string, unknown> | undefined, source: number) {
  const slots = (field: unknown) => {
    if (!field || typeof field !== 'object') return null
    const values: unknown = (field as Record<number, unknown>)[source]
    return Array.isArray(values) && values.every((n) => isSlot(n) && n !== source && n !== QIDI_BOX_EXTERNAL_SLOT)
      ? values as number[] : null
  }
  const candidates = slots(r?.backup_candidates)
  const order = slots(r?.backup_orders) ?? []
  const editable = r?.backup_editable === true ? candidates : null
  // Backups shows only when there's an order to change or a spool to add.
  return { order, candidates: editable, offered: !!editable && (order.length > 0 || editable.length > 0) }
}

export function moveBackup(order: number[], slot: number, to: number) {
  const from = order.indexOf(slot)
  if (from < 0 || from === to || to < 0 || to >= order.length) return order
  const next = order.slice()
  next.splice(from, 1)
  next.splice(to, 0, slot)
  return next
}

export const backupCommand = (slot: number, order: number[]) =>
  `VO_BOX_BACKUPS SLOT=${slot} ORDER=${order.join(',') || 'clear'}`
