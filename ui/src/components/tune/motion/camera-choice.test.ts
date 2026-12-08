import { describe, expect, it } from 'vitest'
import { motionCamera } from './camera-choice'
import type { Webcam } from '../../../screens/Home'

const cam = (name: string) => ({ name, stream_url: `/${name}`, rotation: 0 }) as unknown as Webcam

describe('motionCamera', () => {
  const cams = [cam('front'), cam('side')]
  it("shows Home's first chosen camera", () => expect(motionCamera(cams, '["side","front"]')?.name).toBe('side'))
  it('skips a chosen camera that is gone', () => expect(motionCamera(cams, '["old","front"]')?.name).toBe('front'))
  it('falls back to the first camera', () => {
    expect(motionCamera(cams, null)?.name).toBe('front')
    expect(motionCamera(cams, 'not json')?.name).toBe('front')
  })
  it('shows none without a camera', () => expect(motionCamera([], '["front"]')).toBeNull())
})
