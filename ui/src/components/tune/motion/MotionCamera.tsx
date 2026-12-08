// The printer's camera beside Motion's tests, so the toolhead can be watched while it shakes. It shows the camera Home
// shows first, else the first camera, and nothing on a printer without one.
import { readLocal } from '../../../lib/browser'
import { CameraView, useWebcams } from '../../../screens/Home'
import { motionCamera } from './camera-choice'

export function MotionCamera() {
  const cam = motionCamera(useWebcams(), readLocal('vo-home-cams'))
  if (!cam) return null
  return (
    <div className="motion-cam">
      <CameraView cam={cam} fit />
    </div>
  )
}
