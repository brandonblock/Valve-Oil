// Shake&Tune: Valve Oil's vo_shaketune on a Max 4. Its five commands (AXES_SHAPER_CALIBRATION, COMPARE_BELTS_RESPONSES,
// CREATE_VIBRATIONS_PROFILE, AXES_MAP_CALIBRATION, EXCITATE_AXIS_AT_FREQ) run for a few seconds each, publish
// printer.vo_shaketune as they measure and analyze, and save a result in config/vo_shaketune/<tool>/. The results are
// real ones the Rust analyzer wrote from synthetic captures, the UI's test fixtures
// (src/components/tune/fixtures/shaketune/), whatever the command's parameters. A result of each tool is there from the
// start. VO_SHAKETUNE_APPLY is answered by tune.mjs, which keeps the pending SAVE_CONFIG items.
import { readFileSync } from 'node:fs'

const FOLDER = 'vo_shaketune'
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const FIXTURES = new URL('../../src/components/tune/fixtures/shaketune/', import.meta.url)
const fixture = (tool) => JSON.parse(readFileSync(new URL(`${tool}.json`, FIXTURES), 'utf8'))

/** The input shaper fixture measured X; for Y only its axis changes, so Apply goes to Y. */
function inputShaper(axis) {
  const r = fixture('input_shaper')
  r.params = { ...r.params, axis }
  r.data = { ...r.data, axis }
  return r
}

const stamp = (d) => {
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`
}

export function install(fake) {
  const { set, pushConsole, rpcError } = fake
  const st = () => fake.state.status
  let status = { active: false, tool: null, phase: null, message: '', last_result: null, last_error: null }
  const publish = (changes) => {
    status = { ...status, ...changes }
    set('vo_shaketune', status)
  }

  const save = (result, label, ageDays = 0) => {
    const when = new Date(Date.now() - ageDays * 86400e3)
    const name = `${stamp(when)}${label ? `-${label}` : ''}`
    const saved = { ...result, name, created: when.toISOString().slice(0, 19) }
    const path = `${FOLDER}/${result.tool}/${name}.json`
    fake.putFile('config', path, JSON.stringify(saved), ageDays)
    return { path, summary: result.summary ?? [] }
  }

  // A result of each tool from the start, a few days old.
  save(inputShaper('x'), 'X', 2)
  save(inputShaper('y'), 'Y', 2)
  save(fixture('belts'), null, 2)
  save(fixture('vibrations'), null, 3)
  save(fixture('axes_map'), null, 4)
  save(fixture('static_freq'), null, 4)

  const homed = () => ['x', 'y', 'z'].every((a) => (st().toolhead?.homed_axes ?? '').includes(a))

  async function run(tool, measures, analyze) {
    if (status.active) throw rpcError('A Shake&Tune test is already running')
    if (!homed()) throw rpcError('Must home axis first: 195.000 195.000 30.000 [0.000]')
    set('idle_timeout', { state: 'Printing' })
    publish({ active: true, tool, phase: 'moving', message: '', last_error: null })
    try {
      for (const m of measures) {
        publish({ message: m })
        pushConsole(`// ${m}...`)
        for (let f = 5; f <= 133; f += 16) (pushConsole(`// Testing frequency ${f} Hz`), await sleep(250))
      }
      publish({ phase: 'analyzing', message: '' })
      pushConsole('// Analyzing the measurements')
      await sleep(1800)
      let last = null
      for (const r of analyze()) {
        const saved = save(...r)
        for (const line of saved.summary) pushConsole(`// ${line}`)
        last = saved.path
      }
      publish({ active: false, phase: null, message: '', last_result: last })
    } catch (e) {
      publish({ active: false, phase: null, message: '', last_error: e.message })
      throw e
    } finally {
      set('idle_timeout', { state: 'Ready' })
    }
  }

  fake.commands({
    AXES_SHAPER_CALIBRATION: 'Perform standard axis input shaper tests on one or both XY axes to select the best input shaper filter',
    COMPARE_BELTS_RESPONSES: 'Perform a custom half-axis test to analyze and compare the frequency profiles of individual belts on CoreXY or CoreXZ printers',
    CREATE_VIBRATIONS_PROFILE: 'Run a series of motions to find speed/angle ranges where the printer could be exposed to VFAs',
    AXES_MAP_CALIBRATION: 'Perform a set of movements to measure the orientation of the accelerometer',
    EXCITATE_AXIS_AT_FREQ: 'Maintain a specified excitation frequency for a period of time',
    VO_SHAKETUNE_APPLY: 'Use a Shake&Tune input shaper result and store it for SAVE_CONFIG',
  })

  fake.gcode(async (C, p) => {
    switch (C) {
      case 'AXES_SHAPER_CALIBRATION': {
        const axis = String(p.AXIS ?? 'all').toLowerCase()
        const axes = axis === 'all' ? ['x', 'y'] : [axis]
        await run('input_shaper', axes.map((a) => `Measuring ${a.toUpperCase()}`), () => axes.map((a) => [inputShaper(a), a.toUpperCase()]))
        return true
      }
      case 'COMPARE_BELTS_RESPONSES':
        await run('belts', ['Measuring belt A', 'Measuring belt B'], () => [[fixture('belts'), null]])
        return true
      case 'CREATE_VIBRATIONS_PROFILE':
        await run('vibrations', ['Measuring angle 45 degrees', 'Measuring angle 135 degrees'], () => [[fixture('vibrations'), null]])
        return true
      case 'AXES_MAP_CALIBRATION':
        await run('axes_map', ['Moving X, Y, then Z'], () => [[fixture('axes_map'), null]])
        return true
      case 'EXCITATE_AXIS_AT_FREQ':
        await run('static_freq', [`Holding ${p.FREQUENCY ?? 25} Hz along ${String(p.AXIS ?? 'x').toUpperCase()}`], () => [[fixture('static_freq'), null]])
        return true
    }
    return false
  })

  fake.status((s) => {
    s.vo_shaketune = status
  })
}
