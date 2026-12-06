// The print start's stages (Valve Oil's vo_start_stages), for Home's print card. A print started here runs a Max 4
// start with a Box load, 4 seconds a stage: it plans the stages, reports each as it begins, and clears them when the
// print begins, is cancelled, or ends. A pause holds the stage it's in.

const STAGE_SECONDS = 4

export function install(fake) {
  const { set, state } = fake
  let run = 0

  fake.status((status) => {
    status.vo_start_stages = { stages: [], current: -1, details: {} }
  })

  const report = (stages, current, details) => set('vo_start_stages', { stages, current, details })
  const running = () => ['printing', 'paused'].includes(state.status.print_stats.state)
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

  async function start(id) {
    const slot = String(state.status.save_variables?.variables?.value_t0 ?? 'slot0')
    const stages = ['homing', 'load', 'clean_nozzle', 'heat_bed', 'level', 'home_z', 'mesh', 'heat_nozzle', 'prime']
    const details = { heat_bed: '60', heat_nozzle: '220' }
    set('heater_bed', { target: 60 })
    set('extruder', { target: 140 })
    report(stages, -1, details)
    for (let i = 0; i < stages.length; i++) {
      if (stages[i] === 'load') details.load = slot
      // The mesh chosen in the print dialog, or a fresh adaptive mesh.
      if (stages[i] === 'mesh') details.mesh = state.status.vo_print_choice?.mesh_profile ?? ''
      if (stages[i] === 'heat_nozzle') set('extruder', { target: 220 })
      report(stages, i, { ...details })
      for (let s = 0; s < STAGE_SECONDS || state.status.print_stats.state === 'paused'; s++) {
        await sleep(1000)
        if (id !== run || !running()) return report([], -1, {})
      }
    }
    report([], -1, {})
  }

  fake.wrap('printer.print.start', (params, ws, next) => {
    const result = next(params, ws)
    run++
    start(run)
    return result
  })
}
