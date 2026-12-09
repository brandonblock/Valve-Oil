// Valve Oil's probe Z offset reset notice (`vo_probe_offset_notice`). `--probe-offset-reset` (or
// `VO_PROBE_OFFSET_RESET [FROM=-0.12] [TO=-0.05]` from the console) starts with the installer having reset a probe
// offset of -0.120 mm to the Max 4's -0.050 mm, unacknowledged: prints refuse to start, as vo_print_guard refuses
// them, until VO_PROBE_OFFSET_ACKNOWLEDGE.
const OBJECT = 'vo_probe_offset_notice'
const REFUSED = "Valve Oil reset the probe's Z offset to QIDI's value, which changes how high the nozzle prints. Acknowledge it in Valve Oil UI, on the VO screen, or in Fluidd, or with VO_PROBE_OFFSET_ACKNOWLEDGE, then start the print again."

const notice = (from, to) => ({ pending: true, from, to, adjust: Math.round((to - from) * 1000) / 1000 })

export function install(fake) {
  const { state, set, pushConsole } = fake
  const pending = () => state.status[OBJECT]?.pending === true

  fake.status((st) => {
    st[OBJECT] = 'probe-offset-reset' in fake.args ? notice(-0.12, -0.05) : { pending: false, from: null, to: null, adjust: null }
  })

  fake.commands({
    VO_PROBE_OFFSET_ACKNOWLEDGE: "Acknowledges that Valve Oil reset the probe's Z offset to QIDI's value, so prints can start",
    VO_PROBE_OFFSET_RESET: "Fake Moonraker: a probe Z offset reset waiting to be acknowledged",
  })

  fake.wrap('printer.print.start', (p, ws, next) => {
    if (pending()) throw fake.rpcError(REFUSED)
    return next(p, ws)
  })

  fake.gcode((C, p) => {
    if (C === 'VO_PROBE_OFFSET_ACKNOWLEDGE') {
      if (!pending()) return (pushConsole('// There is no probe Z offset reset to acknowledge.'), true)
      set(OBJECT, { pending: false })
      pushConsole('// Probe Z offset reset acknowledged. Set the Z offset only with the print Z offset from now on.')
      return true
    }
    if (C === 'VO_PROBE_OFFSET_RESET') {
      set(OBJECT, notice(Number(p.FROM ?? -0.12), Number(p.TO ?? -0.05)))
      return true
    }
    if (pending() && (C === 'SDCARD_PRINT_FILE' || C === 'M24')) throw fake.rpcError(REFUSED)
    return false
  })
}
