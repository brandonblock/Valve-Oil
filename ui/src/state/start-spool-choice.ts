// A print start paused to ask whether to print every filament from the external spool. Valve Oil's print start pauses
// this way when it finds filament at the toolhead with the Box hub clear and the file uses several filaments (or doesn't
// say how many), and reports it as _VO_START_SPOOL_CHOICE's pending. RESUME, from any client, prints from the external
// spool; cancelling the print clears it.

/** The Klipper object that reports the question, subscribed in printer.ts. */
export const START_SPOOL_CHOICE_OBJECT = 'gcode_macro _VO_START_SPOOL_CHOICE'

/** Whether the paused print waits for that answer. */
export function startSpoolChoicePending(status: Record<string, Record<string, unknown> | undefined>): boolean {
  return status.print_stats?.state === 'paused' && Number(status[START_SPOOL_CHOICE_OBJECT]?.pending) === 1
}
