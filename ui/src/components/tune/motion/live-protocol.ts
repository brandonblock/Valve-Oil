// The live accelerometer's WebSocket frames from vo-status (/vo-status/live), decoded byte for byte as
// openspec/changes/archive/2026-12-08-tune-motion-live/design.md "Interfaces between the parts" lays them out. vo-status's encoder is
// rust/vo-services/src/status/accel.rs; the two are tested against the same layout.
//
// Binary frames, little-endian:
//   Spectrum (type 1), a 32-byte header then four planes of n u16 (x, y, z, sum), then the phase:
//     0 u8 type · 1 u8 flags (bit 0: frequency set) · 2 u16 n · 4 f32 bin width Hz · 8 f32 sample rate ·
//     12 f32 excitation Hz (NaN when none) · 16 u32 read errors · 20 u32 overflows · 24 u32 dropped datagrams ·
//     28 u32 frame sequence · 32 x[n] y[n] z[n] sum[n] · u8 phase length · phase UTF-8
//     each level round(1000 × (log10(power) + 10)) clamped to 0..65535, 0 for no power, power in (mm/s²)²/Hz
//   Traces (type 2), a 16-byte header then three planes of k i16 (x, y, z) in mm/s² ÷ 4:
//     0 u8 type · 1 u8 axes (3) · 2 u16 k · 4 f32 rate (400) · 8 f64 print time of the last sample
// Text frames are JSON with a `type`: state, peaks, tap.
//
// The planes are typed-array views on the message's own buffer, not copies, whenever the host is little-endian and
// the plane is aligned (always, for a whole message).

export const FRAME_SPECTRUM = 1
export const FRAME_TRACES = 2
export const SPECTRUM_HEADER = 32
export const TRACES_HEADER = 16
/** A trace sample's step: i16 × 4 = mm/s². */
export const TRACE_SCALE = 4

export type SpectrumFrame = {
  type: 'spectrum'
  /** The excitation frequency, when a test or hold sets one. */
  freq: number | null
  binWidth: number
  sampleRate: number
  readErrors: number
  overflows: number
  dropped: number
  seq: number
  /** Levels per bin from 0 Hz: round(1000 × (log10(power) + 10)), 0 for no power. */
  x: Uint16Array
  y: Uint16Array
  z: Uint16Array
  sum: Uint16Array
  /** The running measurement, such as `X`, `A` or `vib_an45_00sp12_50`, empty when none. */
  phase: string
}

export type TracesFrame = {
  type: 'traces'
  rate: number
  /** Klipper's print time of the last sample. */
  time: number
  /** Samples in mm/s² ÷ 4. */
  x: Int16Array
  y: Int16Array
  z: Int16Array
}

export type LiveState = 'streaming' | 'printing' | 'idle' | 'unavailable'
export type Axis = 'x' | 'y' | 'z'
export type LivePeak = { axis: Axis; freq: number; zeta: number | null; power: number }
export type TapState = 'armed' | 'recording' | 'done' | 'none'

export type TextFrame =
  | { type: 'state'; state: LiveState; reason: string | null }
  | { type: 'peaks'; peaks: LivePeak[] }
  | { type: 'tap'; state: TapState; peaks: LivePeak[] }

const LITTLE_ENDIAN = new Uint8Array(new Uint16Array([1]).buffer)[0] === 1

function u16Plane(view: DataView, offset: number, n: number): Uint16Array {
  const at = view.byteOffset + offset
  if (LITTLE_ENDIAN && at % 2 === 0) return new Uint16Array(view.buffer, at, n)
  const out = new Uint16Array(n)
  for (let i = 0; i < n; i++) out[i] = view.getUint16(offset + i * 2, true)
  return out
}

function i16Plane(view: DataView, offset: number, n: number): Int16Array {
  const at = view.byteOffset + offset
  if (LITTLE_ENDIAN && at % 2 === 0) return new Int16Array(view.buffer, at, n)
  const out = new Int16Array(n)
  for (let i = 0; i < n; i++) out[i] = view.getInt16(offset + i * 2, true)
  return out
}

const utf8 = new TextDecoder()

const asView = (data: ArrayBuffer | ArrayBufferView): DataView =>
  data instanceof ArrayBuffer ? new DataView(data) : new DataView(data.buffer, data.byteOffset, data.byteLength)

/** One binary frame; null for one too short for what its header says or of a type this UI doesn't know. */
export function decodeFrame(data: ArrayBuffer | ArrayBufferView): SpectrumFrame | TracesFrame | null {
  const view = asView(data)
  if (view.byteLength < 1) return null
  const type = view.getUint8(0)
  if (type === FRAME_SPECTRUM) return decodeSpectrum(view)
  if (type === FRAME_TRACES) return decodeTraces(view)
  return null
}

function decodeSpectrum(view: DataView): SpectrumFrame | null {
  if (view.byteLength < SPECTRUM_HEADER) return null
  const flags = view.getUint8(1)
  const n = view.getUint16(2, true)
  const planes = SPECTRUM_HEADER + n * 8
  if (view.byteLength < planes + 1) return null
  const phaseLength = view.getUint8(planes)
  if (view.byteLength < planes + 1 + phaseLength) return null
  const freq = view.getFloat32(12, true)
  return {
    type: 'spectrum',
    freq: flags & 1 && Number.isFinite(freq) ? freq : null,
    binWidth: view.getFloat32(4, true),
    sampleRate: view.getFloat32(8, true),
    readErrors: view.getUint32(16, true),
    overflows: view.getUint32(20, true),
    dropped: view.getUint32(24, true),
    seq: view.getUint32(28, true),
    x: u16Plane(view, SPECTRUM_HEADER, n),
    y: u16Plane(view, SPECTRUM_HEADER + n * 2, n),
    z: u16Plane(view, SPECTRUM_HEADER + n * 4, n),
    sum: u16Plane(view, SPECTRUM_HEADER + n * 6, n),
    phase: phaseLength ? utf8.decode(new Uint8Array(view.buffer, view.byteOffset + planes + 1, phaseLength)) : '',
  }
}

function decodeTraces(view: DataView): TracesFrame | null {
  if (view.byteLength < TRACES_HEADER) return null
  const axes = view.getUint8(1)
  const k = view.getUint16(2, true)
  if (axes !== 3) return null
  if (view.byteLength < TRACES_HEADER + k * 6) return null
  return {
    type: 'traces',
    rate: view.getFloat32(4, true),
    time: view.getFloat64(8, true),
    x: i16Plane(view, TRACES_HEADER, k),
    y: i16Plane(view, TRACES_HEADER + k * 2, k),
    z: i16Plane(view, TRACES_HEADER + k * 4, k),
  }
}

/** A level's log10 of power; -10 (1e-10) for a bin with no power. */
export const levelLog = (level: number) => level / 1000 - 10
/** A level's power in (mm/s²)²/Hz; 0 for none. */
export const levelPower = (level: number) => (level ? 10 ** (level / 1000 - 10) : 0)
/** Power as a level, as vo-status writes it. */
export const powerLevel = (power: number) => (power > 0 ? Math.max(0, Math.min(65535, Math.round(1000 * (Math.log10(power) + 10)))) : 0)

const AXES: readonly string[] = ['x', 'y', 'z']
const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)

function peaksOf(v: unknown): LivePeak[] {
  if (!Array.isArray(v)) return []
  const out: LivePeak[] = []
  for (const p of v) {
    if (!p || typeof p !== 'object') continue
    const r = p as Record<string, unknown>
    const axis = typeof r.axis === 'string' ? r.axis.toLowerCase() : ''
    const freq = num(r.freq)
    if (!AXES.includes(axis) || freq == null) continue
    out.push({ axis: axis as Axis, freq, zeta: num(r.zeta), power: num(r.power) ?? 0 })
  }
  return out
}

/** One text frame, or null for one this UI doesn't know or can't read. */
export function parseTextFrame(text: string): TextFrame | null {
  let m: unknown
  try {
    m = JSON.parse(text)
  } catch {
    return null
  }
  if (!m || typeof m !== 'object') return null
  const r = m as Record<string, unknown>
  switch (r.type) {
    case 'state': {
      const state = r.state
      if (state !== 'streaming' && state !== 'printing' && state !== 'idle' && state !== 'unavailable') return null
      return { type: 'state', state, reason: typeof r.reason === 'string' && r.reason ? r.reason : null }
    }
    case 'peaks':
      return { type: 'peaks', peaks: peaksOf(r.peaks) }
    case 'tap': {
      const state = r.state
      if (state !== 'armed' && state !== 'recording' && state !== 'done' && state !== 'none') return null
      return { type: 'tap', state, peaks: state === 'done' ? peaksOf(r.peaks) : [] }
    }
  }
  return null
}

// ---- what the UI sends ----

export const tapMessage = () => JSON.stringify({ tap: true })
export const resumeMessage = () => JSON.stringify({ resume: true })
/** Sets the hold's target; the viewer that sends it owns the hold. Frequencies go to 0.1 Hz. */
export const holdMessage = (axis: 'x' | 'y', freq: number) => JSON.stringify({ hold: { axis, freq: Math.round(freq * 10) / 10 } })
export const stopHoldMessage = () => JSON.stringify({ hold: null })
