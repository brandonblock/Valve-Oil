import type { Webcam } from '../../../screens/Home'

/** Home's first chosen camera (CameraDeck's `vo-home-cams`) when it still exists, else the first camera. */
export function motionCamera(cams: Webcam[], saved: string | null): Webcam | null {
  let names: unknown = []
  try {
    names = JSON.parse(saved ?? '[]')
  } catch {
    names = []
  }
  const first = Array.isArray(names) ? names.find((n): n is string => typeof n === 'string' && cams.some((c) => c.name === n)) : undefined
  return cams.find((c) => c.name === first) ?? cams[0] ?? null
}
