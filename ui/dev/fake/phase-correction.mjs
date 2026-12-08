// Phase correction: Valve Oil's vo_phase_correction on a Plus 5's X and Y motors (the fake's other plugins model a
// Max 4, which has no microstep counter, so this one stands in for the printer phase correction supports).
// VO_PHASE_CORRECTION_CALIBRATE and _VERIFY run for about 20 and 30 seconds, publish printer.vo_phase_correction with
// its progress, rewrite config/vo_phase_correction/progress.json after every point or run as vo-services does, and
// save a report. The reports and profile are the UI's test fixtures (src/components/tune/fixtures/phase_correction/),
// whatever the command's parameters. _ENABLE, _DISABLE, _RESTORE, _STOP and _STATUS answer as the module does.
//
// Pick the state with `--phase-correction <state>`, or switch at runtime with `VO_PHASE_CORRECTION_STATE NAME=<state>`:
//   ready          calibrated and on, a calibration and a verification report there from the start (the default)
//   off            calibrated, switched off
//   uncalibrated   no profile and no reports
//   setup-changed  calibrated and on, stepper_y's run current changed since
//   unavailable    QIDI's Klipper is running
import { readFileSync, readdirSync } from 'node:fs'

const FOLDER = 'vo_phase_correction'
const STATES = ['ready', 'off', 'uncalibrated', 'setup-changed', 'unavailable']
const MOTORS = ['stepper_x', 'stepper_y']
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
// VO_PC_FIXTURES=<folder> serves other reports, such as ones copied from a printer.
const FIXTURES = process.env.VO_PC_FIXTURES ? new URL(`file://${process.env.VO_PC_FIXTURES.replace(/\/?$/, '/')}`) : new URL('../../src/components/tune/fixtures/phase_correction/', import.meta.url)

function fixtures() {
  let names = []
  try {
    names = readdirSync(FIXTURES).filter((n) => n.endsWith('.json'))
  } catch {
    // No fixtures: the commands run and fail as on a printer without data.
  }
  const read = (n) => JSON.parse(readFileSync(new URL(n, FIXTURES), 'utf8'))
  // The report converted from the Plus 5's run, when there is one, else any.
  const pick = (format) => {
    const all = names.map((n) => ({ n, j: read(n) })).filter((x) => x.j?.format === format)
    return (all.find((x) => x.j.source === 'upstream') ?? all[0])?.j ?? null
  }
  const profiles = names.filter((n) => /profile/.test(n) && read(n)?.steppers)
  const profileName = profiles.find((n) => /upstream/.test(n)) ?? profiles[0]
  return { calibration: pick('vo-phase-correction-calibration'), verify: pick('vo-phase-correction-verify'), profile: profileName ? read(profileName) : null }
}

/** A session stamp (20261208-011209) as local time, or now when it isn't one. */
const sessionDate = (session) => {
  const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})$/.exec(session ?? '')
  return m ? new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]) : new Date()
}
/** Days from a time to now, for a file's modified time; never negative. */
const ageOf = (d) => Math.max(0, (Date.now() - d.getTime()) / 86400e3)

const stamp = (d) => {
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`
}

export function install(fake) {
  const { set, pushConsole, rpcError } = fake
  const fx = fixtures()
  const printing = () => ['printing', 'paused'].includes(fake.state.status.print_stats?.state)
  const homed = () => ['x', 'y', 'z'].every((a) => (fake.state.status.toolhead?.homed_axes ?? '').includes(a))
  let status = {}
  let stopping = false
  let state = 'ready'
  let calibrated = false
  let changed = new Set()
  const publish = (changes) => {
    status = { ...status, ...changes }
    set('vo_phase_correction', status)
  }
  const motors = () =>
    Object.fromEntries(
      MOTORS.map((m) => {
        const why = !calibrated ? 'not calibrated' : changed.has(m) ? 'setup changed' : !status.enabled ? 'off' : null
        return [m, { corrected: why == null, why }]
      }),
    )
  const refresh = () => publish({ motors: motors() })
  const put = (name, value, ageDays = 0) => fake.putFile('config', `${FOLDER}/${name}`, JSON.stringify(value), ageDays)

  // A new report, named by now; a fixture keeps its own session's name and time, as the printer wrote it.
  const saveReport = (kind, report, { fixture = false, session: named = null } = {}) => {
    const when = fixture ? sessionDate(report.session) : new Date()
    const session = fixture ? report.session : (named ?? stamp(when))
    const name = `${kind}-${session}.json`
    const finished = fixture && report.finished ? report.finished : when.toISOString().slice(0, 19) + 'Z'
    put(name, { ...report, session, finished, profile: kind === 'calibration' ? 'profile.json' : null }, ageOf(when))
    return `${FOLDER}/${name}`
  }

  function apply(name) {
    if (!STATES.includes(name)) throw rpcError(`VO_PHASE_CORRECTION_STATE NAME= takes ${STATES.join(', ')}`)
    state = name
    calibrated = name !== 'uncalibrated' && name !== 'unavailable'
    changed = new Set(name === 'setup-changed' ? ['stepper_y'] : [])
    status = {
      available: name !== 'unavailable',
      reason: name === 'unavailable' ? "Phase correction needs Valve Oil's Klipper. QIDI's Klipper is running." : null,
      enabled: calibrated && name !== 'off',
      phase: null,
      progress: null,
      message: '',
      motors: {},
      last_report: null,
      last_error: null,
    }
    if (calibrated && fx.profile) {
      const calibrated = fx.calibration ? sessionDate(fx.calibration.session) : new Date()
      put('profile.json', fx.profile, ageOf(calibrated))
      put('profile.prev.json', fx.profile, ageOf(calibrated) + 4)
      if (fx.calibration) status.last_report = saveReport('calibration', fx.calibration, { fixture: true })
      if (fx.verify) saveReport('verify', fx.verify, { fixture: true })
    }
    status.motors = motors()
    set('vo_phase_correction', status)
  }

  const refuse = () => {
    if (!status.available) throw rpcError(status.reason)
    if (printing()) throw rpcError('Phase correction is refused while a print is running or paused.')
  }

  async function session(mode) {
    refuse()
    if (status.phase) throw rpcError('A phase correction measurement is already running.')
    if (!homed()) throw rpcError('Must home axis first: 195.000 195.000 30.000 [0.000]')
    const report = mode === 'calibrate' ? fx.calibration : fx.verify
    if (!report) throw rpcError('The fake has no fixture for this report.')
    if (mode === 'verify' && !calibrated) throw rpcError('Verification needs a calibrated motor. Run VO_PHASE_CORRECTION_CALIBRATE first.')
    stopping = false
    const session = stamp(new Date())
    // The steps of the session: a point per motor, speed and direction (calibration), a run each (verification).
    const steps = []
    if (mode === 'calibrate') {
      for (const [motor, m] of Object.entries(report.motors))
        for (const speed of m.speeds)
          for (const dir of [1, -1]) steps.push({ motor, speed, dir, kind: 'probe', arm: null, points: (m.points ?? []).filter((p) => p.speed === speed && p.dir === dir) })
    } else {
      for (const r of report.rows ?? []) steps.push({ motor: r.motor, speed: r.speed, dir: r.dir, kind: 'verify', arm: r.arm, row: r })
    }
    const total = steps.length
    const points = []
    const runs = []
    const progress = (done, current) =>
      put('progress.json', { format: 'vo-phase-correction-progress', version: 1, session, mode, done, total, current, points, runs })
    set('idle_timeout', { state: 'Printing' })
    publish({ phase: 'moving', progress: { done: 0, total }, message: '', last_error: null })
    pushConsole(`// Phase correction ${mode === 'calibrate' ? 'calibration' : 'verification'} ${session}: ${total} ${mode === 'calibrate' ? 'points' : 'runs'}`)
    const wait = mode === 'calibrate' ? 420 : 120
    try {
      for (let i = 0; i < steps.length; i++) {
        const s = steps[i]
        const current = { motor: s.motor, speed: s.speed, dir: s.dir, kind: s.kind, arm: s.arm }
        progress(i, current)
        publish({ progress: { done: i, total }, message: '' })
        await sleep(wait)
        if (mode === 'calibrate') {
          for (const p of s.points) points.push({ motor: s.motor, speed: p.speed, dir: p.dir, harmonic: p.h, before_um: p.before_um, after_um: p.ok ? p.after_um : p.before_um, ok: p.ok })
          const h = s.points.map((p) => `H${p.h} ${p.before_um.toFixed(2)}→${p.after_um.toFixed(2)}`).join(', ')
          pushConsole(`// ${s.motor} ${s.speed} mm/s ${s.dir > 0 ? '+' : '-'}: ${h} um`)
        } else {
          const r = s.row
          runs.push({ motor: r.motor, speed: r.speed, dir: r.dir, arm: r.arm, repeat: r.rep, harmonic_um: r.disp_harm, band_um: r.disp_band })
        }
        if (stopping) throw new Error('Phase correction stopped. Nothing was saved, and the previous profile stays in use.')
      }
      progress(total, null)
      publish({ phase: 'analyzing', progress: { done: total, total } })
      await sleep(1500)
      const path = saveReport(mode === 'calibrate' ? 'calibration' : 'verify', report, { session })
      if (mode === 'calibrate') {
        if (fx.profile) put('profile.json', { ...fx.profile, calibration: session })
        calibrated = true
        changed = new Set()
        status.enabled = true
      }
      for (const line of report.summary ?? []) pushConsole(`// ${line}`)
      publish({ phase: null, progress: null, message: '', last_report: path })
      refresh()
    } catch (e) {
      publish({ phase: null, progress: null, message: '', last_error: e.message })
      throw rpcError(e.message)
    } finally {
      set('idle_timeout', { state: 'Ready' })
    }
  }

  fake.commands({
    VO_PHASE_CORRECTION_CALIBRATE: 'Measure the X and Y motors and save a phase correction profile',
    VO_PHASE_CORRECTION_VERIFY: 'Measure the X and Y motors with the correction off and on',
    VO_PHASE_CORRECTION_ENABLE: 'Switch phase correction on',
    VO_PHASE_CORRECTION_DISABLE: 'Switch phase correction off',
    VO_PHASE_CORRECTION_RESTORE: 'Go back to the phase correction profile from before the last calibration',
    VO_PHASE_CORRECTION_STOP: 'Stop a phase correction measurement after the current run',
    VO_PHASE_CORRECTION_STATUS: "Report each motor's phase correction",
    VO_PHASE_CORRECTION_STATE: 'Fake Moonraker: switch the phase correction scenario',
  })
  fake.settings({ vo_phase_correction: { steppers: ['stepper_x', 'stepper_y'], calibration_center: [162, 162], calibration_area: [10, 10, 316, 310], calibration_margin: 10, calibration_max_speed: 250, calibration_accel: 4000, harmonics: [1, 2, 4] } })

  fake.gcode(async (C, p) => {
    switch (C) {
      case 'VO_PHASE_CORRECTION_CALIBRATE':
        await session('calibrate')
        return true
      case 'VO_PHASE_CORRECTION_VERIFY':
        await session('verify')
        return true
      case 'VO_PHASE_CORRECTION_ENABLE':
      case 'VO_PHASE_CORRECTION_DISABLE':
        refuse()
        if (!calibrated) throw rpcError('No phase correction profile. Run VO_PHASE_CORRECTION_CALIBRATE first.')
        status.enabled = C.endsWith('ENABLE')
        refresh()
        pushConsole(`// Phase correction ${status.enabled ? 'on' : 'off'}`)
        return true
      case 'VO_PHASE_CORRECTION_RESTORE':
        refuse()
        pushConsole('// Restored the previous phase correction profile')
        if (fx.profile) put('profile.json', fx.profile)
        return true
      case 'VO_PHASE_CORRECTION_STOP':
        if (status.phase) {
          stopping = true
          pushConsole('// Phase correction stops after the current run')
        }
        return true
      case 'VO_PHASE_CORRECTION_STATUS':
        for (const [m, s] of Object.entries(status.motors ?? {})) pushConsole(`// ${m}: ${s.corrected ? 'corrected' : s.why}`)
        return true
      case 'VO_PHASE_CORRECTION_STATE':
        apply(String(p.NAME ?? 'ready').toLowerCase())
        return true
    }
    return false
  })

  // Klipper's webhook, as Moonraker forwards it: a running session holds the G-code mutex, so the card stops it here.
  fake.handle({
    'printer.vo_phase_correction.stop': () => {
      const running = !!status.phase
      if (running) {
        stopping = true
        pushConsole('// Phase correction stops after the current run')
      }
      return { stopping: running }
    },
  })

  fake.status((s) => {
    s.vo_phase_correction = status
  })
  apply(fake.args['phase-correction'] ?? state)
}
