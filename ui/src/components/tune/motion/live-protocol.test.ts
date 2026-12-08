// Frames written by hand from the layout in openspec/changes/archive/2026-12-08-tune-motion-live/design.md "Interfaces between the parts",
// byte by byte, so the decoder is held to the document rather than to an encoder written beside it.
import { describe, expect, it } from 'vitest'
import { decodeFrame, holdMessage, levelLog, levelPower, parseTextFrame, powerLevel, resumeMessage, stopHoldMessage, tapMessage, type SpectrumFrame, type TracesFrame } from './live-protocol'

/** A little-endian byte writer. */
class Bytes {
  private out: number[] = []
  u8(v: number) {
    this.out.push(v & 0xff)
    return this
  }
  u16(v: number) {
    return this.u8(v).u8(v >> 8)
  }
  i16(v: number) {
    return this.u16(v < 0 ? v + 0x10000 : v)
  }
  u32(v: number) {
    return this.u16(v & 0xffff).u16(v >>> 16)
  }
  f32(v: number) {
    const b = new Uint8Array(new Float32Array([v]).buffer)
    b.forEach((x) => this.u8(x))
    return this
  }
  f64(v: number) {
    const b = new Uint8Array(new Float64Array([v]).buffer)
    b.forEach((x) => this.u8(x))
    return this
  }
  raw(b: Uint8Array) {
    b.forEach((x) => this.u8(x))
    return this
  }
  get length() {
    return this.out.length
  }
  buffer() {
    return new Uint8Array(this.out).buffer
  }
}

function spectrum({ flags = 0, freq = NaN, phase = '', planes }: { flags?: number; freq?: number; phase?: string; planes: number[][] }) {
  const n = planes[0].length
  const b = new Bytes().u8(1).u8(flags).u16(n).f32(0.78125).f32(1599.5).f32(freq).u32(3).u32(7).u32(11).u32(0xfffffffe)
  expect(b.length).toBe(32)
  for (const p of planes) for (const v of p) b.u16(v)
  const name = new TextEncoder().encode(phase)
  b.u8(name.length).raw(name)
  return b.buffer()
}

describe('spectrum frames', () => {
  it('decodes the header, the four planes and the phase', () => {
    const f = decodeFrame(spectrum({ flags: 1, freq: 42.5, phase: 'vib_an45_00sp12_50', planes: [[0, 1000], [10000, 11000], [65535, 2], [12000, 13000]] })) as SpectrumFrame
    expect(f.type).toBe('spectrum')
    expect(f.freq).toBe(42.5)
    expect(f.binWidth).toBe(0.78125)
    expect(f.sampleRate).toBeCloseTo(1599.5, 3)
    expect([f.readErrors, f.overflows, f.dropped, f.seq]).toEqual([3, 7, 11, 0xfffffffe])
    expect([...f.x]).toEqual([0, 1000])
    expect([...f.y]).toEqual([10000, 11000])
    expect([...f.z]).toEqual([65535, 2])
    expect([...f.sum]).toEqual([12000, 13000])
    expect(f.phase).toBe('vib_an45_00sp12_50')
  })

  it('takes the planes as views on the message, not copies', () => {
    const buf = spectrum({ planes: [[1, 2, 3], [4, 5, 6], [7, 8, 9], [10, 11, 12]] })
    const f = decodeFrame(buf) as SpectrumFrame
    expect(f.x.buffer).toBe(buf)
    expect(f.sum.byteOffset).toBe(32 + 3 * 2 * 3)
  })

  it('copies a plane that would be misaligned in a larger buffer', () => {
    const inner = new Uint8Array(spectrum({ planes: [[1, 2], [3, 4], [5, 6], [7, 8]] }))
    const outer = new Uint8Array(inner.length + 1)
    outer.set(inner, 1)
    const f = decodeFrame(new DataView(outer.buffer, 1, inner.length)) as SpectrumFrame
    expect([...f.y]).toEqual([3, 4])
    expect([...f.sum]).toEqual([7, 8])
  })

  it('has no frequency unless flag bit 0 is set, nor when it is NaN', () => {
    expect((decodeFrame(spectrum({ flags: 0, freq: 30, planes: [[1], [1], [1], [1]] })) as SpectrumFrame).freq).toBeNull()
    expect((decodeFrame(spectrum({ flags: 1, freq: NaN, planes: [[1], [1], [1], [1]] })) as SpectrumFrame).freq).toBeNull()
    expect((decodeFrame(spectrum({ flags: 1, planes: [[1], [1], [1], [1]], phase: '' })) as SpectrumFrame).phase).toBe('')
  })

  it('reads a phase in UTF-8', () => {
    expect((decodeFrame(spectrum({ planes: [[1], [1], [1], [1]], phase: 'Ремень B' })) as SpectrumFrame).phase).toBe('Ремень B')
  })

  it('refuses a frame shorter than its header says', () => {
    const whole = new Uint8Array(spectrum({ planes: [[1, 2], [3, 4], [5, 6], [7, 8]], phase: 'X' }))
    expect(decodeFrame(whole.slice(0, 31).buffer)).toBeNull()
    expect(decodeFrame(whole.slice(0, 32 + 15).buffer)).toBeNull()
    expect(decodeFrame(whole.slice(0, whole.length - 1).buffer)).toBeNull()
    expect(decodeFrame(new ArrayBuffer(0))).toBeNull()
    expect(decodeFrame(new Uint8Array([9, 0, 0, 0]).buffer)).toBeNull()
  })
})

describe('traces frames', () => {
  const traces = (k: number, axes = 3) => {
    const b = new Bytes().u8(2).u8(axes).u16(k).f32(400).f64(12345.678)
    expect(b.length).toBe(16)
    for (let a = 0; a < 3; a++) for (let i = 0; i < k; i++) b.i16(a * 100 + i - (a === 2 ? 1000 : 0))
    return b.buffer()
  }

  it('decodes the rate, the last print time and three i16 planes', () => {
    const f = decodeFrame(traces(4)) as TracesFrame
    expect(f.type).toBe('traces')
    expect(f.rate).toBe(400)
    expect(f.time).toBe(12345.678)
    expect([...f.x]).toEqual([0, 1, 2, 3])
    expect([...f.y]).toEqual([100, 101, 102, 103])
    expect([...f.z]).toEqual([-800, -799, -798, -797])
  })

  it('refuses a short frame or other than three axes', () => {
    expect(decodeFrame(new Uint8Array(traces(4)).slice(0, 16 + 23).buffer)).toBeNull()
    expect(decodeFrame(traces(2, 2))).toBeNull()
  })
})

describe('levels', () => {
  it('maps 1000 × (log10(power) + 10) both ways', () => {
    expect(powerLevel(1)).toBe(10000)
    expect(powerLevel(1e6)).toBe(16000)
    expect(powerLevel(0)).toBe(0)
    expect(powerLevel(1e60)).toBe(65535)
    expect(levelLog(13000)).toBe(3)
    expect(levelPower(13000)).toBeCloseTo(1000, 6)
    expect(levelPower(0)).toBe(0)
  })
})

describe('text frames', () => {
  it('reads state, peaks and tap frames', () => {
    expect(parseTextFrame('{"type":"state","state":"printing","reason":null}')).toEqual({ type: 'state', state: 'printing', reason: null })
    expect(parseTextFrame('{"type":"state","state":"unavailable","reason":"No accelerometer"}')).toEqual({ type: 'state', state: 'unavailable', reason: 'No accelerometer' })
    expect(parseTextFrame('{"type":"peaks","peaks":[{"axis":"X","freq":42.2,"zeta":0.09,"power":1e5},{"axis":"q","freq":1},{"axis":"y","freq":38.6}]}')).toEqual({
      type: 'peaks',
      peaks: [
        { axis: 'x', freq: 42.2, zeta: 0.09, power: 1e5 },
        { axis: 'y', freq: 38.6, zeta: null, power: 0 },
      ],
    })
    expect(parseTextFrame('{"type":"tap","state":"armed"}')).toEqual({ type: 'tap', state: 'armed', peaks: [] })
    expect(parseTextFrame('{"type":"tap","state":"done","peaks":[{"axis":"z","freq":61,"zeta":0.12,"power":3}]}')).toEqual({ type: 'tap', state: 'done', peaks: [{ axis: 'z', freq: 61, zeta: 0.12, power: 3 }] })
  })

  it('ignores what it doesn’t know', () => {
    expect(parseTextFrame('not json')).toBeNull()
    expect(parseTextFrame('{"type":"state","state":"sleeping"}')).toBeNull()
    expect(parseTextFrame('{"type":"hello"}')).toBeNull()
    expect(parseTextFrame('[1,2]')).toBeNull()
  })
})

describe('commands', () => {
  it('writes the JSON the design gives', () => {
    expect(JSON.parse(tapMessage())).toEqual({ tap: true })
    expect(JSON.parse(resumeMessage())).toEqual({ resume: true })
    expect(JSON.parse(holdMessage('x', 42.54))).toEqual({ hold: { axis: 'x', freq: 42.5 } })
    expect(JSON.parse(stopHoldMessage())).toEqual({ hold: null })
  })
})
