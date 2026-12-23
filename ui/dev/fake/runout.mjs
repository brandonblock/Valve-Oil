// A print paused because a QIDI Box slot ran out, and Valve Oil's VO_RUNOUT_CONTINUE (vo_box_runout_continue).
//
// `--scenario runout` (or `VO_SCENARIO NAME=runout`) starts the printing scenario's print paused because 1C, T2's
// slot, ran out: 1C's inlet is empty, the toolhead sensor clear, and the nozzle off, as QIDI's PAUSE leaves it. 2D holds
// the same Polymaker PETG, so the printer offers it first, then the external spool.
//
// VO_RUNOUT_CONTINUE SLOT=<n> refuses as Klipper does: without a runout pause, for a slot it didn't offer, or for a slot
// with no filament at its inlet. Otherwise it saves value_t2 and resumes as RESUME does, heating, then loading and
// purging for 8 seconds, or for SLOT=16 waiting 8 seconds for the external spool's filament. `VO_RUNOUT_FAIL` makes
// the next continue fail as a load QIDI couldn't finish. The print stays paused, T2 keeps 1C, and the status says why.
// `VO_RUNOUT_REFILL` puts a new spool in 1C, which the printer then offers. Resume with 1C still empty heats, then
// stays paused on QDE_004_005, as QIDI's resume does.
//
// `--scenario tangled` pauses the same print because the Box couldn't feed 1C (QDE_004_013, as from a tangled spool):
// 1C's filament is still at its inlet, the hub, and the toolhead, 1C is marked Tangled, and the printer offers only 2D.
// VO_RUNOUT_CONTINUE continues from 2D as after a runout. Resume carries on from 1C, as when its filament was freed,
// and clears its mark. `VO_BOX_TANGLE_CLEAR SLOT=<n>` clears a slot's mark, and Load of a Tangled slot is refused.
//
// `--scenario no-slot` pauses the same print at its start because its file prints with T8, which has no slot on two
// Boxes. The printer offers the slots with the file's PLA, and VO_RUNOUT_CONTINUE gives T8 the chosen one and prints.
//
// `VO_PAUSE_REASON REASON=<reason> [STEP=<QIDI Box step>]` pauses the print as one that paused on its own, with
// vo_load_alert's reason (external_runout, reload_failed, box_step, step_loss, z_offset, paused_by_print), for Home's pause
// card. Resume and cancel clear it.
const RUNOUT = { runout: false, source: '', cause: '', tool: -1, runout_slot: -1, family: '', color: '', choices: [], suggested: -1, continuing: -1, error: '' }
const TOOL = 2
const SLOT = 2
const EXTERNAL = 16
const label = (i) => (i === EXTERNAL ? 'the external spool' : `${Math.floor(i / 4) + 1}${'ABCD'[i % 4]}`)

export function install(fake) {
  const { state, set, pushConsole, rpcError, sleep } = fake
  let failNext = false

  fake.commands({ VO_RUNOUT_CONTINUE: 'Continue a print paused by a QIDI Box slot runout from SLOT=<n>', VO_BOX_TANGLE_CLEAR: "Clear a Box slot's Tangled mark" })

  fake.status((st, scenario) => {
    st.vo_box_runout_continue = { ...RUNOUT, mode: 'type_color', tangled: [] }
    st.vo_load_alert = { waiting: false, pause: null }
    st.print_stats_manager = { main_status: 'ready', sub_status: '' }
    if (!['runout', 'tangled', 'no-slot'].includes(scenario)) return
    Object.assign(st.print_stats, { filename: 'planter_ribbed.gcode.3mf', state: 'paused', print_duration: 4440, total_duration: 4850, filament_used: 7400, info: { current_layer: 149, total_layer: 240 } })
    Object.assign(st.virtual_sdcard, { progress: 0.62, is_active: false })
    Object.assign(st.display_status, { progress: 0.62 })
    Object.assign(st.extruder, { temperature: 160, target: 0 })
    Object.assign(st.heater_bed, { temperature: 60.1, target: 60 })
    Object.assign(st.pause_resume, { is_paused: true })
    Object.assign(st.idle_timeout, { state: 'Ready' })
    st.toolhead.homed_axes = 'xyz'
    st.print_stats_manager = { main_status: 'pausing', sub_status: 'box_filament_exhausted' }
    st[`box_stepper slot${SLOT}`].runout_button = 1
    st['filament_switch_sensor filament_switch_sensor'].filament_detected = false
    Object.assign(st.save_variables.variables, { extrude_state: TOOL, last_load_slot: `slot${SLOT}`, slot_sync: `slot${SLOT}` })
    st.multi_color_controller.box = { ...st.multi_color_controller.box, b_endstop_state: 1, last_load_slot: `slot${SLOT}` }
    st.vo_box_runout_continue = { ...RUNOUT, mode: 'type_color', runout: true, source: 'box', tool: TOOL, runout_slot: SLOT, family: 'PETG', choices: [7, EXTERNAL], suggested: 7 }
    state.console.push({ message: 'Filament run out', time: fake.now(), type: 'response' })
    if (scenario === 'no-slot') {
      Object.assign(st.print_stats, { print_duration: 0, total_duration: 310, filament_used: 0, info: { current_layer: null, total_layer: null } })
      st.virtual_sdcard.progress = st.display_status.progress = 0.01
      st.print_stats_manager = { main_status: 'pausing', sub_status: '' }
      st[`box_stepper slot${SLOT}`].runout_button = 0
      Object.assign(st.vo_box_runout_continue, { cause: 'no_slot', tool: 8, runout_slot: 8, family: 'PLA', color: '#E46FA8', choices: [0, 1, 5], suggested: -1 })
      state.console.pop()
      return
    }
    if (scenario !== 'tangled') return
    st.print_stats_manager = { main_status: 'pausing', sub_status: '' }
    st[`box_stepper slot${SLOT}`].runout_button = 0
    st['filament_switch_sensor filament_switch_sensor'].filament_detected = true
    st.save_variables.variables.slot_sync = `slot${SLOT}`
    st.multi_color_controller.box.b_endstop_state = 0
    Object.assign(st.vo_box_runout_continue, { cause: 'tangled', choices: [7], tangled: [SLOT] })
    state.console.pop()
    state.console.push({ message: '!! Code:QDE_004_013', time: fake.now(), type: 'response' })
  })

  for (const method of ['printer.print.resume', 'printer.print.cancel']) {
    fake.wrap(method, (p, ws, next) => {
      if (state.status.vo_load_alert?.pause) set('vo_load_alert', { pause: null })
      return next(p, ws)
    })
  }

  // Resume tries the slot that ran out again: with its inlet still empty, QIDI's load stops on QDE_004_005 and the
  // print stays paused with the nozzle off.
  fake.wrap('printer.print.resume', async (p, ws, next) => {
    const st = state.status
    const r = st.vo_box_runout_continue
    if (!r.runout || st.print_stats.state !== 'paused') return next(p, ws)
    if (st[`box_stepper slot${r.runout_slot}`]?.runout_button === 0) {
      set('vo_box_runout_continue', { ...RUNOUT, tangled: r.tangled.filter((n) => n !== r.runout_slot) })
      return next(p, ws)
    }
    set('vo_pause_timeout', { resuming: true })
    set('extruder', { target: 220 })
    while (st.extruder.temperature < 218 && st.print_stats.state === 'paused') await sleep(500)
    set('vo_pause_timeout', { resuming: false })
    set('extruder', { target: 0 })
    pushConsole('!! Code:QDE_004_005')
    pushConsole('Printer resume failed')
    return 'ok'
  })

  fake.gcode(async (C, p) => {
    if (C === 'VO_RUNOUT_FAIL') {
      failNext = true
      return true
    }
    if (C === 'VO_RUNOUT_REFILL') {
      set(`box_stepper slot${SLOT}`, { runout_button: 0 })
      const r = state.status.vo_box_runout_continue
      if (r.runout && !r.choices.includes(SLOT)) set('vo_box_runout_continue', { choices: [...r.choices.filter((c) => c !== EXTERNAL), SLOT, EXTERNAL] })
      return true
    }
    if (C === 'VO_BOX_TANGLE_CLEAR') {
      const slot = Number(p.SLOT)
      const tangled = state.status.vo_box_runout_continue.tangled
      if (!tangled.includes(slot)) pushConsole(`${label(slot)} isn't marked Tangled.`)
      else {
        set('vo_box_runout_continue', { tangled: tangled.filter((n) => n !== slot) })
        pushConsole(`${label(slot)} is no longer marked Tangled.`)
      }
      return true
    }
    if (C === 'VO_PAUSE_REASON') {
      if (state.status.print_stats.state === 'printing') await fake.handlers['printer.print.pause']({})
      if (state.status.print_stats.state !== 'paused') throw rpcError('VO_PAUSE_REASON: no print is running.')
      set('vo_load_alert', { pause: { reason: String(p.REASON ?? 'paused_by_print').toLowerCase(), step: String(p.STEP ?? '').toUpperCase(), since: Date.now() / 1000 } })
      return true
    }
    if (C !== 'VO_RUNOUT_CONTINUE') return false
    const st = state.status
    const r = st.vo_box_runout_continue
    const slot = Number(p.SLOT)
    if (r.continuing >= 0) throw rpcError(`VO_RUNOUT_CONTINUE: already continuing from ${label(r.continuing)}.`)
    if (!r.runout || st.print_stats.state !== 'paused') throw rpcError("VO_RUNOUT_CONTINUE: the print isn't paused for a Box slot that ran out.")
    if (!r.choices.includes(slot)) throw rpcError(`VO_RUNOUT_CONTINUE: slot ${p.SLOT} isn't offered for this runout.`)
    if (slot !== EXTERNAL && st[`box_stepper slot${slot}`]?.runout_button !== 0) throw rpcError(`VO_RUNOUT_CONTINUE: ${label(slot)} has no filament at its inlet. Load a spool into it first.`)
    const vars = () => st.save_variables.variables
    const previous = vars()[`value_t${r.tool}`]
    pushConsole(`// Continuing the print from ${label(slot)}.`)
    set('vo_box_runout_continue', { continuing: slot, error: '' })
    set('save_variables', { variables: { ...vars(), [`value_t${r.tool}`]: `slot${slot}` } })
    set('vo_pause_timeout', { resuming: true })
    set('extruder', { target: 220 })
    while (st.extruder.temperature < 218 && st.print_stats.state === 'paused') await sleep(500)
    if (st.print_stats.state === 'paused') await sleep(8000)
    set('vo_pause_timeout', { resuming: false })
    if (failNext) {
      failNext = false
      const error = `${label(slot)} didn't load, so the print is still paused. Code:QDE_004_006; Message:Extruder loading failure.`
      pushConsole('!! Code:QDE_004_006; Message:Extruder loading failure.')
      set('extruder', { target: 0 })
      set('save_variables', { variables: { ...vars(), [`value_t${r.tool}`]: previous } })
      set('vo_box_runout_continue', { continuing: -1, error })
      throw rpcError(`VO_RUNOUT_CONTINUE: ${error}`)
    }
    set('save_variables', { variables: { ...vars(), last_load_slot: `slot${slot}`, slot_sync: `slot${slot}` } })
    set('filament_switch_sensor filament_switch_sensor', { filament_detected: true })
    set('multi_color_controller', { box: { ...st.multi_color_controller.box, b_endstop_state: slot === EXTERNAL ? 1 : 0, last_load_slot: `slot${slot}` } })
    set('vo_box_runout_continue', { ...RUNOUT, tangled: r.tangled })
    set('print_stats_manager', { main_status: 'printing', sub_status: '' })
    set('print_stats', { state: 'printing' })
    set('pause_resume', { is_paused: false })
    set('virtual_sdcard', { is_active: true })
    set('idle_timeout', { state: 'Printing' })
    return true
  })
}
