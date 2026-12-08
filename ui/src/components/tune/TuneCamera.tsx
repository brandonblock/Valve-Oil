// The printer's camera on Tune's tabs, so the toolhead and bed can be watched while a calibration moves them. It shows
// the camera Home shows first, else the first camera, and nothing on a printer without one.
import { readLocal } from '../../lib/browser'
import { CameraView, useWebcams } from '../../screens/Home'
import { motionCamera } from './camera-choice'

/** `card` frames it as a card, as on Bed and Probe; Motion sets it in its own panel. */
export function TuneCamera({ card }: { card?: boolean }) {
  const cam = motionCamera(useWebcams(), readLocal('vo-home-cams'))
  if (!cam) return null
  const view = (
    <div className="tune-cam">
      <CameraView cam={cam} fit />
    </div>
  )
  return card ? <section className="card p-2.5!">{view}</section> : view
}
