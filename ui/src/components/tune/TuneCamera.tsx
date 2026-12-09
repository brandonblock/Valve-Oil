// The printer's camera on Tune's tabs, so the toolhead and bed can be watched while a calibration moves them. It shows
// the camera Home shows first, else the first camera, and nothing on a printer without one.
import { readLocal } from '../../lib/browser'
import { CameraView, useWebcams } from '../../screens/Home'
import { motionCamera } from './camera-choice'

/** The camera Tune shows, or none. */
export function useTuneCamera() {
  return motionCamera(useWebcams(), readLocal('vo-home-cams'))
}

/**
 * `card` frames it as a card, as on Bed and Probe; Motion sets it in its own panel. `tall` lets it grow to nearly the
 * screen's height instead of a third of it, where it has a column of its own on a wide screen.
 */
export function TuneCamera({ card, tall }: { card?: boolean; tall?: boolean }) {
  const cam = useTuneCamera()
  if (!cam) return null
  const view = (
    <div className={`tune-cam ${tall ? 'tune-cam-tall' : ''}`}>
      <CameraView cam={cam} fit />
    </div>
  )
  return card ? <section className="card p-2.5!">{view}</section> : view
}
