// Frames written by vo-status's encoder (rust/vo-services/src/status/accel.rs), decoded here so the two can't drift.
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { decodeFrame, parseTextFrame, type SpectrumFrame, type TracesFrame } from './live-protocol'

type Fixture = {
  binary: { name: string; hex: string; decoded: Record<string, unknown> }[]
  text: { text: string; decoded: Record<string, unknown> }[]
}

const fixture: Fixture = JSON.parse(
  readFileSync(
    fileURLToPath(new URL('../../../../../rust/vo-services/src/status/accel/testdata/live-frames.json', import.meta.url)),
    'utf8',
  ),
)

const bytes = (hex: string) => new Uint8Array(hex.match(/../g)!.map((b) => parseInt(b, 16)))

describe("vo-status's frames", () => {
  for (const { name, hex, decoded: want } of fixture.binary) {
    it(`decodes ${name}`, () => {
      const frame = decodeFrame(bytes(hex))
      expect(frame).not.toBeNull()
      if (want.type === 1) {
        const f = frame as SpectrumFrame
        expect(f.type).toBe('spectrum')
        expect(f.freq).toBe(want.frequency_set ? want.frequency : null)
        expect(f.binWidth).toBeCloseTo(want.bin_width as number, 6)
        expect(f.sampleRate).toBeCloseTo(want.rate as number, 3)
        expect(f.readErrors).toBe(want.errors)
        expect(f.overflows).toBe(want.overflows)
        expect(f.dropped).toBe(want.dropped)
        expect(f.seq).toBe(want.sequence)
        expect(f.x.length).toBe(want.bins)
        for (const axis of ['x', 'y', 'z', 'sum'] as const) expect(Array.from(f[axis])).toEqual(want[axis])
        expect(f.phase).toBe(want.phase)
      } else {
        const f = frame as TracesFrame
        expect(f.type).toBe('traces')
        expect(f.rate).toBeCloseTo(want.rate as number, 3)
        expect(f.time).toBe(want.time)
        expect(f.x.length).toBe(want.count)
        for (const axis of ['x', 'y', 'z'] as const) expect(Array.from(f[axis])).toEqual(want[axis])
      }
    })
  }

  for (const { text, decoded: want } of fixture.text) {
    it(`parses ${text}`, () => {
      const frame = parseTextFrame(text)
      expect(frame).not.toBeNull()
      expect(frame!.type).toBe(want.type)
      if (frame!.type === 'state') expect(frame).toEqual({ ...want, reason: want.reason ?? null })
      else if (frame!.type === 'peaks') expect(frame!.peaks).toEqual(want.peaks)
      else {
        expect(frame!.state).toBe(want.state)
        expect(frame!.peaks).toEqual(want.peaks ?? [])
      }
    })
  }
})
