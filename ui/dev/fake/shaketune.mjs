// Shake&Tune: Valve Oil's vo_shaketune on a Max 4. Its five commands (AXES_SHAPER_CALIBRATION, COMPARE_BELTS_RESPONSES,
// CREATE_VIBRATIONS_PROFILE, AXES_MAP_CALIBRATION, EXCITATE_AXIS_AT_FREQ) run for a few seconds each, publish
// printer.vo_shaketune as they measure and analyze (`stage` moving then analyzing, `phase` the running measurement,
// `step` and `steps`), and save a result in config/vo_shaketune/<tool>/. Sweeps and moves go through accel.mjs, so the live view
// draws them: a sweep runs 8 times faster than on a printer. The results are
// real ones the Rust analyzer wrote from synthetic captures, the UI's test fixtures
// (src/components/tune/fixtures/shaketune/), whatever the command's parameters; the belts result gains an imbalance.
// A result of each tool is there from the start. VO_SHAKETUNE_APPLY is answered by tune.mjs, which keeps the pending
// SAVE_CONFIG items.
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

/** The belts fixture with the imbalance the analysis reports when one belt is much stronger. */
function belts() {
  const r = fixture('belts')
  r.data = { ...r.data, imbalance: { state: 'found', stronger: 'B', ratio: 1.42, from_hz: 60, to_hz: 95, lowers_health: true }, band: [10, 110] }
  r.warnings = [...(r.warnings ?? []), 'Belt B is 1.42 times stronger than belt A from 60 to 95 Hz.']
  return r
}

const stamp = (d) => {
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`
}

export function install(fake) {
  const { set, pushConsole, rpcError } = fake
  const st = () => fake.state.status
  let status = { active: false, tool: null, stage: null, phase: '', step: 0, steps: 0, hold: null, live: false, message: '', last_result: null, last_error: null }
  const publish = (changes) => {
    status = { ...status, ...changes }
    set('vo_shaketune', status)
  }
  fake.shaketune = { publish, status: () => status }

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
  save(belts(), null, 2)
  save(fixture('vibrations'), null, 3)
  save(fixture('axes_map'), null, 4)
  save(fixture('static_freq'), null, 4)

  const homed = () => ['x', 'y', 'z'].every((a) => (st().toolhead?.homed_axes ?? '').includes(a))

  const accel = () => fake.accel
  const span = (p, rt) => {
    const from = Number(p.FREQ_START ?? rt.min_freq ?? 5)
    const to = Number(p.FREQ_END ?? rt.max_freq ?? 133.33)
    // Klipper sweeps at hz_per_sec (1 Hz/s); the fake goes 8 times faster.
    return { from, to, seconds: Math.max(4, (to - from) / (Number(rt.hz_per_sec ?? 1) * 8)) }
  }
  // tune.mjs's [resonance_tester].
  const tester = () => ({ min_freq: 5, max_freq: 133.33, hz_per_sec: 1 })

  /** Each measure is [phase, run]; run() takes as long as the measurement does. */
  async function run(tool, measures, analyze) {
    if (status.active) throw rpcError('A Shake&Tune test is already running')
    if (accel()?.holding) throw rpcError('A frequency hold is running')
    if (!homed()) throw rpcError('Must home axis first: 195.000 195.000 30.000 [0.000]')
    set('idle_timeout', { state: 'Printing' })
    publish({ active: true, tool, stage: 'moving', phase: '', step: 0, steps: measures.length > 1 ? measures.length : 0, message: '', last_error: null })
    try {
      for (const [i, [phase, measure, message]] of measures.entries()) {
        publish({ phase, step: measures.length > 1 ? i + 1 : 0, message: message ?? '' })
        if (message) pushConsole(`// ${message}...`)
        await measure()
      }
      publish({ stage: 'analyzing', phase: '', step: 0, steps: 0, message: '' })
      pushConsole('// Analyzing the measurements')
      await sleep(1800)
      let last = null
      for (const r of analyze()) {
        const saved = save(...r)
        for (const line of saved.summary) pushConsole(`// ${line}`)
        last = saved.path
      }
      publish({ active: false, stage: null, phase: '', step: 0, steps: 0, message: '', last_result: last })
    } catch (e) {
      publish({ active: false, stage: null, phase: '', step: 0, steps: 0, message: '', last_error: e.message })
      throw e
    } finally {
      set('idle_timeout', { state: 'Ready' })
    }
  }

  const sweep = (axis, p, label) => [
    label,
    () => (accel() ? accel().sweep({ axis, ...span(p, tester()), phase: label }) : sleep(2000)),
    `Measuring ${label.length === 1 && 'AB'.includes(label) ? `belt ${label}` : label}`,
  ]
  const moveFor = (phase, seconds, broadband, lines) => () => (accel() ? accel().move({ phase, seconds, broadband, lines }) : sleep(seconds * 1000))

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
        await run('input_shaper', axes.map((a) => sweep(a, p, a.toUpperCase())), () => axes.map((a) => [inputShaper(a), a.toUpperCase()]))
        return true
      }
      case 'COMPARE_BELTS_RESPONSES':
        await run('belts', [sweep('a', p, 'A'), sweep('b', p, 'B')], () => [[belts(), null]])
        return true
      case 'CREATE_VIBRATIONS_PROFILE': {
        const min = Number(p.MIN_SPEED ?? 2)
        const max = Number(p.MAX_SPEED ?? 200)
        const inc = Math.max(1, Number(p.SPEED_INCREMENT ?? 2))
        const speeds = []
        for (let v = min; v <= max + 1e-9; v += inc) speeds.push(v)
        if (speeds[speeds.length - 1] !== max) speeds.push(max)
        const steps = []
        for (const angle of [45, 135])
          for (const v of speeds) {
            const name = `vib_an${angle.toFixed(2)}sp${v.toFixed(2)}`.replace(/\./g, '_')
            // A motor's step rate rings at a speed-dependent frequency, louder near the toolhead's modes.
            const f = 18 + v * 0.55
            const lines = [{ axis: angle === 45 ? 'x' : 'y', f, amp: 0.25 + v / 400 }]
            steps.push([name, moveFor(name, Math.max(0.12, Math.min(0.6, 28 / (speeds.length * 2))), { x: 2 + v / 40, y: 2 + v / 40, z: 1.2 }, lines)])
          }
        await run('vibrations', steps, () => [[fixture('vibrations'), null]])
        return true
      }
      case 'AXES_MAP_CALIBRATION':
        await run(
          'axes_map',
          ['X', 'Y', 'Z'].map((a) => [`axesmap_${a}`, moveFor(`axesmap_${a}`, 1.6, { x: a === 'X' ? 40 : 1.5, y: a === 'Y' ? 40 : 1.5, z: a === 'Z' ? 40 : 1.5 }, []), `Moving along ${a}`]),
          () => [[fixture('axes_map'), null]],
        )
        return true
      case 'EXCITATE_AXIS_AT_FREQ': {
        const axis = String(p.AXIS ?? 'x').toLowerCase()
        const f = Number(p.FREQUENCY ?? 25)
        const label = axis.toUpperCase()
        const plane = axis === 'a' || axis === 'b' ? 'x' : axis
        await run('static_freq', [[label, moveFor(label, Math.min(6, Number(p.DURATION ?? 30) / 5), undefined, [{ axis: plane, f, amp: 1 }]), `Holding ${f} Hz along ${label}`]], () => [[fixture('static_freq'), null]])
        return true
      }
    }
    return false
  })

  fake.status((s) => {
    s.vo_shaketune = status
  })
}
