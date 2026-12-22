import { describe, expect, it } from 'vitest'
import { pauseReason } from './pause-reason'

const paused = (pause: unknown, runout = false) => ({
  print_stats: { state: 'paused' },
  vo_load_alert: { waiting: false, pause },
  vo_box_runout_continue: { runout },
})

describe('pauseReason', () => {
  it('names why the print paused itself', () => {
    for (const reason of ['external_runout', 'reload_failed', 'step_loss', 'z_offset', 'paused_by_print']) {
      expect(pauseReason(paused({ reason, step: '', since: 1765300000 }))).toEqual({ reason, step: '' })
    }
  })

  it('carries the Box step that stopped', () => {
    expect(pauseReason(paused({ reason: 'box_step', step: 'EXT_CUT', since: 1765300000 }))).toEqual({ reason: 'box_step', step: 'EXT_CUT' })
  })

  it('leaves a Box slot runout and the spool question to their own screens', () => {
    expect(pauseReason(paused({ reason: 'box_runout', step: '', since: 1 }))).toBeNull()
    expect(pauseReason(paused({ reason: 'spool_choice', step: '', since: 1 }))).toBeNull()
  })

  it('leaves an external runout with a Box to the runout screen', () => {
    expect(pauseReason(paused({ reason: 'external_runout', step: '', since: 1 }, true))).toBeNull()
  })

  it("shows nothing for the operator's own pause, a reason it doesn't know, or a print that isn't paused", () => {
    expect(pauseReason(paused(null))).toBeNull()
    expect(pauseReason(paused({ reason: 'something_new', step: '', since: 1 }))).toBeNull()
    expect(pauseReason({ ...paused({ reason: 'step_loss', step: '', since: 1 }), print_stats: { state: 'printing' } })).toBeNull()
    expect(pauseReason({ print_stats: { state: 'paused' } })).toBeNull()
  })
})
