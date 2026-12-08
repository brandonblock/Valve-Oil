// Motion's one requestAnimationFrame: the scope's canvases and the level meters each add a callback. Browsers don't
// run it while the page is hidden, so nothing draws then.

export type FrameCallback = (now: number, dt: number) => void

export class FrameLoop {
  private callbacks = new Set<FrameCallback>()
  private id = 0
  private last = 0

  add(fn: FrameCallback) {
    this.callbacks.add(fn)
    return () => void this.callbacks.delete(fn)
  }

  start() {
    if (this.id) return
    const tick = (now: number) => {
      const dt = this.last ? Math.min(0.25, (now - this.last) / 1000) : 1 / 60
      this.last = now
      for (const fn of this.callbacks) fn(now, dt)
      this.id = requestAnimationFrame(tick)
    }
    this.id = requestAnimationFrame(tick)
  }

  stop() {
    if (this.id) cancelAnimationFrame(this.id)
    this.id = 0
    this.last = 0
  }
}
