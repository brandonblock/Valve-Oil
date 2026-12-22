// Why a print paused without the operator asking, as Valve Oil's vo_load_alert reports it once the pause settles. The
// operator's own pause reports none. A Box slot runout and the print start's spool question have screens of their
// own, and so does any runout vo_box_runout_continue offers choices for, so Home's card shows only the others.
import type { Status } from './printer'
import { record } from '../lib/json'

const CARD_REASONS = ['external_runout', 'reload_failed', 'box_step', 'step_loss', 'z_offset', 'paused_by_print'] as const

export type PauseReasonCode = (typeof CARD_REASONS)[number]

export interface PauseReason {
  reason: PauseReasonCode
  /** QIDI's Box step the Box stopped on (EXT_CUT, ...) for box_step, else ''. */
  step: string
}

/** The reason Home's pause card shows, or null. */
export function pauseReason(status: Status): PauseReason | null {
  if (status.print_stats?.state !== 'paused' || status.vo_box_runout_continue?.runout === true) return null
  const pause = record(status.vo_load_alert?.pause)
  const reason = CARD_REASONS.find((r) => r === pause.reason)
  if (!reason) return null
  return { reason, step: typeof pause.step === 'string' ? pause.step : '' }
}
