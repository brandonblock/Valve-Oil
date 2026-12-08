// Valve Oil's print start pausing to ask whether to print every filament from the external spool
// (`gcode_macro _VO_START_SPOOL_CHOICE`'s pending).
//
// `--scenario external-start` (or `VO_SCENARIO NAME=external-start`) starts a two-color print paused at its start, before
// any Box motion: Use QIDI Box on, the external spool's filament at the toolhead and the Box hub clear, and the nozzle
// off, as PAUSE leaves it. RESUME (Resume, or the console's RESUME) clears pending, turns the Box off for this print as
// Valve Oil's print start does (enable_box 0, vo_box_off_for_external_tool 1), then heats, purges, and prints as any
// resume. Cancel clears pending and leaves the Box on. When the print ends or is cancelled, the Box comes back on.
const MACRO = 'gcode_macro _VO_START_SPOOL_CHOICE'
const PREP = { EXTRUDER: 220, FIRSTLAYERTEMP: 220, PURGETEMP: 220, BEDTEMP: 60, CHAMBER: 0, CHAMBER_MIN_TEMP: 0 }

export function install(fake) {
  const { state, set, pushConsole } = fake
  const vars = () => state.status.save_variables.variables
  const pending = () => Number(state.status[MACRO]?.pending) === 1

  fake.status((st, scenario) => {
    st[MACRO] = { pending: 0, prep: {} }
    if (scenario !== 'external-start') return
    Object.assign(st.print_stats, { filename: 'planter_ribbed.gcode.3mf', state: 'paused', print_duration: 0, total_duration: 95, filament_used: 0, message: '', info: { current_layer: 0, total_layer: 240 } })
    Object.assign(st.virtual_sdcard, { progress: 0, is_active: false })
    Object.assign(st.display_status, { progress: 0 })
    Object.assign(st.extruder, { temperature: 138, target: 0 })
    Object.assign(st.heater_bed, { temperature: 60.1, target: 60 })
    Object.assign(st.pause_resume, { is_paused: true })
    Object.assign(st.idle_timeout, { state: 'Ready' })
    st.toolhead.homed_axes = 'xyz'
    Object.assign(st.save_variables.variables, { enable_box: 1, slot_sync: 'slot-1' })
    st.multi_color_controller.box = { ...st.multi_color_controller.box, b_endstop_state: 1 }
    st['filament_switch_sensor filament_switch_sensor'].filament_detected = true
    st[MACRO] = { pending: 1, prep: { ...PREP } }
    state.console.push({ message: "The toolhead has filament and the QIDI Box hub is empty, so the filament is the external spool's. Resume to print every filament from the external spool, or cancel the print.", time: fake.now(), type: 'response' })
  })

  fake.wrap('printer.print.resume', async (p, ws, next) => {
    if (!pending() || state.status.print_stats.state !== 'paused') return next(p, ws)
    set(MACRO, { pending: 0 })
    pushConsole('T0 prints from the external spool for this print. Use QIDI Box comes back on when it ends.')
    set('save_variables', { variables: { ...vars(), enable_box: 0, vo_box_off_for_external_tool: 1 } })
    const result = await next(p, ws)
    if (state.status.print_stats.state === 'printing') {
      set('virtual_sdcard', { is_active: true })
      set('idle_timeout', { state: 'Printing' })
    }
    return result
  })

  fake.wrap('printer.print.cancel', (p, ws, next) => {
    if (pending()) set(MACRO, { pending: 0 })
    return next(p, ws)
  })

  // The console's RESUME and CANCEL_PRINT, while the question is pending, do what Resume and Cancel do.
  fake.gcode(async (C) => {
    if (!pending()) return false
    if (C === 'RESUME') return (await fake.handlers['printer.print.resume']({}), true)
    if (C === 'CANCEL_PRINT') return (await fake.handlers['printer.print.cancel']({}), true)
    return false
  })

  // As Valve Oil's end and cancel G-code, Use QIDI Box comes back on once the print the Box was off for ends.
  setInterval(() => {
    const st = state.status
    if (Number(st.save_variables?.variables?.vo_box_off_for_external_tool) !== 1) return
    if (['printing', 'paused'].includes(st.print_stats?.state)) return
    set('save_variables', { variables: { ...vars(), enable_box: 1, vo_box_off_for_external_tool: 0 } })
    pushConsole('Use QIDI Box is on again.')
  }, 1000)
}
