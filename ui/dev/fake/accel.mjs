// The live accelerometer: Valve Oil's status service's /vo-status/live websocket on a Max 4, from mockup C's model of
// a LIS2DW on the toolhead (damped modes per axis, the hotend fan at 133 Hz). It sends the frames vo-status does
// (openspec/changes/archive/2026-12-08-tune-motion-live/design.md "Interfaces between the parts"): spectra and traces ten times a second,
// peaks twice a second, and state and tap frames. It takes tap, resume and hold commands, runs VO_SHAKETUNE_HOLD, and
// gives shaketune.mjs sweeps tagged with their frequency and stepped moves, so a running test draws in Motion.
//
//   --accel live|unavailable|absent     the stream (default live); absent serves no websocket, as an older Valve Oil
//   --accel-idle <seconds>              pause an idle stream after this long (default 600)
//   VO_ACCEL NAME=live|unavailable|idle switches at runtime; idle pauses the stream now
//   VO_ACCEL TAP=none                   the next tap test hears no knock and ends after 15 s
const FS = 1600
const N = 513 // bins from 0 to 400 Hz
const BW = FS / 2048
const TRACE_FS = 400
const TICK = 0.1
const ACCEL_GAIN = 4e4

const MODES = {
  x: [{ f: 42.2, z: 0.091, g: 1 }, { f: 76.6, z: 0.06, g: 0.42 }, { f: 121, z: 0.05, g: 0.1 }],
  y: [{ f: 38.6, z: 0.08, g: 1 }, { f: 94.5, z: 0.05, g: 0.28 }],
  z: [{ f: 61.0, z: 0.12, g: 0.3 }, { f: 142, z: 0.07, g: 0.08 }],
}
const AXES = ['x', 'y', 'z']
const H = (axis, f) => {
  let s = 0
  for (const m of MODES[axis]) {
    const r = f / m.f
    s += m.g / Math.sqrt((1 - r * r) ** 2 + (2 * m.z * r) ** 2)
  }
  return s
}
const coupling = (from, to) => (from === to ? 1 : to === 'z' ? 0.05 : from === 'z' ? 0.06 : 0.11)
const gauss = () => {
  let u = 0
  let v = 0
  while (!u) u = Math.random()
  while (!v) v = Math.random()
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v)
}
const level = (p) => (p > 0 ? Math.max(0, Math.min(65535, Math.round(1000 * (Math.log10(p) + 10)))) : 0)

/** Mockup C's engine on vo-status's bins: what the PSD of each frame shows, eased as a 1.28 s window would. */
class Model {
  constructor() {
    this.t = 0
    this.taps = []
    this.lines = [] // [{ axis, f, amp }]
    this.broadband = { x: 1, y: 1, z: 1 }
    this.psd = { x: new Float64Array(N).fill(50), y: new Float64Array(N).fill(50), z: new Float64Array(N).fill(50) }
    this.trace = { x: [], y: [], z: [] }
    for (let k = 0; k < 20; k++) this.step()
  }
  tap(w) {
    this.taps.push({ t0: this.t, w: w ?? { x: 0.5 + Math.random() * 0.5, y: 0.3 + Math.random() * 0.6, z: 0.15 }, a: 6e5 * (0.6 + Math.random() * 0.6) })
  }
  step() {
    this.t += TICK
    this.taps = this.taps.filter((tp) => this.t - tp.t0 < 3)
    const a = 0.5
    for (const b of AXES) {
      const p = this.psd[b]
      for (let i = 0; i < N; i++) {
        const f = i * BW
        const floor = (35 + 900 * Math.exp(-f / 2.2) + (b === 'z' ? 25 : 0)) * this.broadband[b]
        let v = floor * -Math.log(Math.random() + 1e-9)
        v += 1800 * Math.exp(-(((f - 133.3) / 0.6) ** 2)) * (0.6 + Math.random() * 0.8)
        v += 260 * Math.exp(-(((f - 66.7) / 0.6) ** 2)) * Math.random()
        for (const ln of this.lines) {
          const c = coupling(ln.axis, b)
          const P = ln.amp * c * H(b, ln.f) ** 2 * ACCEL_GAIN
          v += P * Math.exp(-(((f - ln.f) / 0.9) ** 2)) + P * 0.012 * Math.exp(-(((f - 2 * ln.f) / 1.1) ** 2))
          v += P * 0.002 * (H(b, f) ** 2 / (H(b, ln.f) ** 2 + 1)) * Math.random()
        }
        for (const tp of this.taps) {
          const age = this.t - tp.t0
          for (const m of MODES[b]) {
            const r = f / m.f
            const shape = (m.g * m.g) / ((1 - r * r) ** 2 + (2 * m.z * r) ** 2)
            v += tp.a * tp.w[b] * shape * Math.exp(-4 * Math.PI * m.f * m.z * age) * (0.7 + Math.random() * 0.6)
          }
        }
        p[i] = p[i] * (1 - a) + v * a
      }
    }
    // The last 0.1 s of each axis at 400 Hz.
    const k = Math.round(TICK * TRACE_FS)
    for (const b of AXES) {
      const out = []
      for (let j = 0; j < k; j++) {
        const t = this.t - TICK + j / TRACE_FS
        let v = gauss() * 38 * Math.sqrt(this.broadband[b])
        for (const ln of this.lines) v += 2.7 * Math.sqrt(ln.amp * coupling(ln.axis, b) * H(b, ln.f) ** 2 * ACCEL_GAIN) * Math.sin(2 * Math.PI * ln.f * t)
        for (const tp of this.taps) {
          const age = t - tp.t0
          if (age < 0) continue
          for (const m of MODES[b]) v += 1.6 * Math.sqrt(tp.a * tp.w[b]) * m.g * Math.exp(-2 * Math.PI * m.f * m.z * age) * Math.sin(2 * Math.PI * m.f * Math.sqrt(1 - m.z * m.z) * age)
        }
        out.push(v)
      }
      this.trace[b] = out
    }
  }
  sum(i) {
    return this.psd.x[i] + this.psd.y[i] + this.psd.z[i]
  }
  /** Up to 4 local maxima in 5–200 Hz above 12 × the median, with half-power damping, as vo-status finds them. */
  peaks() {
    const lo = Math.round(5 / BW)
    const hi = Math.round(200 / BW)
    const s = new Float64Array(N)
    for (let i = 0; i < N; i++) s[i] = this.sum(i)
    const sorted = Array.from(s.slice(lo, hi)).sort((a, b) => a - b)
    const med = sorted[sorted.length >> 1]
    const w = Math.round(4 / BW)
    const out = []
    for (let i = lo + 1; i < hi - 1; i++) {
      const v = s[i]
      if (v < med * 12) continue
      let ok = true
      for (let k = Math.max(0, i - w); k <= Math.min(N - 1, i + w); k++) if (s[k] > v) ok = false
      if (!ok) continue
      const a = Math.log(s[i - 1])
      const b = Math.log(v)
      const c = Math.log(s[i + 1])
      const d = (a - c) / (2 * (a - 2 * b + c) || 1)
      const freq = (i + Math.max(-0.5, Math.min(0.5, d))) * BW
      let l = i
      let r = i
      while (l > 0 && s[l] > v / 2) l--
      while (r < N - 1 && s[r] > v / 2) r++
      const axis = AXES.reduce((m, k) => (this.psd[k][i] > this.psd[m][i] ? k : m), 'x')
      out.push({ axis, freq: Math.round(freq * 100) / 100, zeta: Math.round((((r - l) * BW) / (2 * freq)) * 1000) / 1000, power: Math.round(v) })
    }
    return out.sort((p, q) => q.power - p.power).slice(0, 4)
  }
}

function spectrumFrame(model, { freq, phase, seq, rate }) {
  const name = Buffer.from(phase ?? '', 'utf8').subarray(0, 255)
  const buf = Buffer.alloc(32 + N * 8 + 1 + name.length)
  buf.writeUInt8(1, 0)
  buf.writeUInt8(freq != null ? 1 : 0, 1)
  buf.writeUInt16LE(N, 2)
  buf.writeFloatLE(BW, 4)
  buf.writeFloatLE(rate, 8)
  buf.writeFloatLE(freq != null ? freq : NaN, 12)
  buf.writeUInt32LE(0, 16)
  buf.writeUInt32LE(0, 20)
  buf.writeUInt32LE(0, 24)
  buf.writeUInt32LE(seq >>> 0, 28)
  for (let i = 0; i < N; i++) {
    buf.writeUInt16LE(level(model.psd.x[i]), 32 + i * 2)
    buf.writeUInt16LE(level(model.psd.y[i]), 32 + (N + i) * 2)
    buf.writeUInt16LE(level(model.psd.z[i]), 32 + (2 * N + i) * 2)
    buf.writeUInt16LE(level(model.sum(i)), 32 + (3 * N + i) * 2)
  }
  buf.writeUInt8(name.length, 32 + N * 8)
  name.copy(buf, 33 + N * 8)
  return buf
}

function tracesFrame(model, time) {
  const k = model.trace.x.length
  const buf = Buffer.alloc(16 + k * 6)
  buf.writeUInt8(2, 0)
  buf.writeUInt8(3, 1)
  buf.writeUInt16LE(k, 2)
  buf.writeFloatLE(TRACE_FS, 4)
  buf.writeDoubleLE(time, 8)
  AXES.forEach((b, a) => {
    for (let j = 0; j < k; j++) buf.writeInt16LE(Math.max(-32768, Math.min(32767, Math.round(model.trace[b][j] / 4))), 16 + (a * k + j) * 2)
  })
  return buf
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

export function install(fake) {
  const mode = String(fake.args.accel ?? 'live')
  if (mode === 'absent') return
  const idleSeconds = Number(fake.args['accel-idle'] ?? 600)
  const model = new Model()
  const viewers = new Set()
  let unavailable = mode === 'unavailable'
  let paused = false
  let streamingSince = Date.now()
  let seq = 0
  let ticks = 0
  let timer = null
  let lastState = null
  let nextTapNone = false
  /** What excites the toolhead now: a test's sweep or step, or a hold. */
  let test = null // { freq, phase, lines, broadband }
  let hold = null // { axis, freq, owner, running, end, resolve }
  let tap = null // { owner, state }

  const st = () => fake.state.status
  const printing = () => ['printing', 'paused'].includes(st().print_stats?.state)
  const shaketune = (changes) => fake.shaketune?.publish(changes)

  const currentState = () => {
    if (unavailable) return { state: 'unavailable', reason: 'No accelerometer is configured for [resonance_tester].' }
    if (printing()) return { state: 'printing', reason: null }
    if (paused) return { state: 'idle', reason: null }
    return { state: 'streaming', reason: null }
  }
  const sendAll = (msg) => {
    for (const ws of viewers) if (ws.readyState === 1) ws.send(msg)
  }
  const sendState = (force = false) => {
    const s = currentState()
    const key = `${s.state}|${s.reason}`
    if (!force && key === lastState) return
    lastState = key
    sendAll(JSON.stringify({ type: 'state', ...s }))
    shaketune({ live: s.state === 'streaming' && viewers.size > 0 })
  }

  const excitation = () => {
    if (test) return { freq: test.freq ?? null, phase: test.phase ?? '' }
    if (hold?.running) return { freq: hold.freq, phase: `hold_${hold.axis}` }
    return { freq: null, phase: '' }
  }

  const tick = () => {
    // A print stops the stream; an idle stream pauses after a while with no test or hold.
    if (!paused && !test && !hold?.running && Date.now() - streamingSince > idleSeconds * 1000) paused = true
    sendState()
    const s = currentState()
    if (s.state !== 'streaming' && !test && !hold?.running) return
    const lines = []
    if (test?.lines) lines.push(...test.lines)
    if (hold?.running) lines.push({ axis: hold.axis, f: hold.freq, amp: 1 })
    model.lines = lines
    model.broadband = test?.broadband ?? { x: 1, y: 1, z: 1 }
    model.step()
    if (s.state !== 'streaming') return
    const { freq, phase } = excitation()
    const rate = 1600 + (Math.random() - 0.5) * 0.8
    sendAll(spectrumFrame(model, { freq, phase, seq: seq++, rate }))
    sendAll(tracesFrame(model, 1000 + model.t))
    if (ticks++ % 5 === 0) sendAll(JSON.stringify({ type: 'peaks', peaks: model.peaks() }))
  }
  const ensureTimer = () => {
    if (viewers.size && !timer) timer = setInterval(tick, TICK * 1000)
    if (!viewers.size && timer && !test && !hold?.running) (clearInterval(timer), (timer = null))
  }

  const stopHold = () => {
    if (!hold) return
    const h = hold
    hold = null
    h.resolve?.()
    shaketune({ hold: null })
  }

  async function runTap(ws) {
    if (tap) return
    tap = { owner: ws, state: 'armed' }
    const say = (state, peaks) => ws.readyState === 1 && ws.send(JSON.stringify({ type: 'tap', state, ...(peaks ? { peaks } : {}) }))
    say('armed')
    if (nextTapNone) {
      nextTapNone = false
      await sleep(15000)
      say('none')
      tap = null
      return
    }
    await sleep(1800 + Math.random() * 1500)
    const w = { x: 0.6 + Math.random() * 0.4, y: 0.4 + Math.random() * 0.5, z: 0.15 }
    model.tap(w)
    say('recording')
    await sleep(1550)
    const jitter = (v, p) => Math.round(v * (1 + (Math.random() - 0.5) * p) * 1000) / 1000
    const peaks = [
      { axis: 'y', freq: jitter(38.6, 0.02), zeta: jitter(0.08, 0.1), power: Math.round(6e5 * w.y) },
      { axis: 'x', freq: jitter(42.2, 0.02), zeta: jitter(0.091, 0.1), power: Math.round(6e5 * w.x) },
      { axis: 'x', freq: jitter(76.6, 0.02), zeta: jitter(0.06, 0.1), power: Math.round(1.1e5 * w.x) },
      { axis: 'y', freq: jitter(94.5, 0.02), zeta: jitter(0.05, 0.1), power: Math.round(4.7e4 * w.y) },
    ]
    say('done', peaks)
    tap = null
  }

  fake.websocket('/vo-status/live', (ws) => {
    viewers.add(ws)
    lastState = null
    ensureTimer()
    sendState(true)
    ws.on('message', (raw) => {
      let m
      try {
        m = JSON.parse(String(raw))
      } catch {
        return
      }
      if (m.tap) void runTap(ws)
      if (m.resume) {
        paused = false
        streamingSince = Date.now()
        sendState()
      }
      if ('hold' in m) {
        if (m.hold == null) {
          if (hold && (!hold.owner || hold.owner === ws)) stopHold()
        } else if (m.hold.axis === 'x' || m.hold.axis === 'y') {
          const freq = Math.max(5, Math.min(133.33, Number(m.hold.freq) || 25))
          if (hold) Object.assign(hold, { axis: m.hold.axis, freq, owner: ws })
          else hold = { axis: m.hold.axis, freq, owner: ws, running: false }
          if (hold.running) shaketune({ hold: { axis: hold.axis, freq: hold.freq, remaining: Math.max(0, Math.round((hold.end - Date.now()) / 1000)) } })
        }
      }
    })
    ws.on('close', () => {
      viewers.delete(ws)
      // The viewer that started a hold leaving stops it at once.
      if (hold?.owner === ws) stopHold()
      if (tap?.owner === ws) tap = null
      if (!viewers.size) shaketune({ live: false })
      ensureTimer()
    })
  })

  const homed = () => ['x', 'y', 'z'].every((a) => (st().toolhead?.homed_axes ?? '').includes(a))

  fake.commands({
    VO_SHAKETUNE_HOLD: 'Shake the toolhead at one frequency, following the live view, until stopped',
    VO_ACCEL: 'Fake Moonraker: switch the live accelerometer (NAME=live|unavailable|idle, TAP=none)',
  })
  fake.gcode(async (C, p) => {
    if (C === 'VO_ACCEL') {
      if (p.TAP === 'none') nextTapNone = true
      if (p.NAME === 'live') ((unavailable = false), (paused = false), (streamingSince = Date.now()))
      if (p.NAME === 'unavailable') unavailable = true
      if (p.NAME === 'idle') paused = true
      sendState()
      return true
    }
    if (C !== 'VO_SHAKETUNE_HOLD') return false
    if (printing()) throw fake.rpcError('VO_SHAKETUNE_HOLD can’t run during a print')
    if (fake.shaketune?.status().active) throw fake.rpcError('A Shake&Tune test is already running')
    if (!homed()) throw fake.rpcError('Must home axis first: 195.000 195.000 30.000 [0.000]')
    const axis = String(p.AXIS ?? 'x').toLowerCase()
    if (axis !== 'x' && axis !== 'y') throw fake.rpcError('AXIS must be X or Y')
    const duration = Math.min(120, Number(p.DURATION ?? 120))
    const leased = p.LEASE === '1'
    if (leased && !hold) throw fake.rpcError('No viewer holds the lease')
    hold ??= { axis, freq: Number(p.FREQUENCY ?? 25), owner: null }
    if (!leased) Object.assign(hold, { axis, freq: Number(p.FREQUENCY ?? hold.freq) })
    hold.running = true
    hold.end = Date.now() + duration * 1000
    fake.set('idle_timeout', { state: 'Printing' })
    fake.pushConsole(`// Moving to the test point, then holding ${hold.freq} Hz along ${hold.axis.toUpperCase()}`)
    ensureTimer()
    const h = hold
    const done = new Promise((resolve) => (h.resolve = resolve))
    const report = setInterval(() => {
      if (hold !== h) return
      const remaining = Math.max(0, Math.round((h.end - Date.now()) / 1000))
      shaketune({ hold: { axis: h.axis, freq: h.freq, remaining } })
      if (!remaining || printing()) stopHold()
    }, 500)
    shaketune({ hold: { axis: h.axis, freq: h.freq, remaining: duration } })
    await done
    clearInterval(report)
    fake.set('idle_timeout', { state: 'Ready' })
    fake.pushConsole('// Hold ended')
    ensureTimer()
    return true
  })

  /** For shaketune.mjs: the test now running, which the stream draws and tags. */
  fake.accel = {
    /** Sweeps `from`→`to` over `seconds` on an axis (x, y) or belt (a, b), tagging frames with the frequency. */
    async sweep({ axis, from, to, seconds, phase }) {
      const t0 = Date.now()
      // Belts shake diagonally; B rings a little harder, so the fake's results have an imbalance to show.
      const parts = axis === 'a' ? [['x', 0.62], ['y', 0.62]] : axis === 'b' ? [['x', 0.75], ['y', 0.75]] : [[axis, 1]]
      test = { freq: from, phase, lines: [] }
      if (!timer) timer = setInterval(tick, TICK * 1000)
      while (Date.now() - t0 < seconds * 1000) {
        const p = (Date.now() - t0) / (seconds * 1000)
        const f = from + (to - from) * p
        test = { freq: f, phase, lines: parts.map(([a, k]) => ({ axis: a, f, amp: k * 0.8 * Math.sqrt(f / 40) })) }
        await sleep(50)
      }
      test = null
      ensureTimer()
    },
    /** A stepped move: broadband motion on the moving axes for `seconds`, tagged with its measurement. */
    async move({ phase, seconds, broadband, lines = [] }) {
      test = { freq: null, phase, lines, broadband }
      if (!timer) timer = setInterval(tick, TICK * 1000)
      await sleep(seconds * 1000)
      test = null
      ensureTimer()
    },
    get holding() {
      return !!hold?.running
    },
  }
}
