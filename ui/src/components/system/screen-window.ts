// The Printer screen's window, as the app shell carries it: whether it's open, and where it sits. The window itself
// loads the first time it opens.
import { createStore } from '../../lib/store'
import { readLocal, saveLocal } from '../../lib/browser'

const KEY = 'vo-remote-screen-window'

/** The window's left and top edges and its width; its height follows the screen's shape. */
export type ScreenWindowGeometry = { x: number; y: number; w: number }

const defaultGeometry = (): ScreenWindowGeometry => {
  const w = 520
  return { x: Math.max(0, window.innerWidth - w - 24), y: 76, w }
}

function savedGeometry(): ScreenWindowGeometry {
  try {
    const g = JSON.parse(readLocal(KEY) ?? 'null')
    if (g && typeof g === 'object' && [g.x, g.y, g.w].every((v) => typeof v === 'number' && Number.isFinite(v))) return { x: g.x, y: g.y, w: g.w }
  } catch {
    // A saved position that doesn't read is replaced.
  }
  return defaultGeometry()
}

export const screenWindow = createStore({ popped: false, geometry: savedGeometry() })

export function setScreenPopped(popped: boolean) {
  screenWindow.set((s) => ({ ...s, popped }))
}

export function toggleScreenWindow() {
  setScreenPopped(!screenWindow.get().popped)
}

export function setScreenGeometry(g: Partial<ScreenWindowGeometry>) {
  const geometry = { ...screenWindow.get().geometry, ...g }
  saveLocal(KEY, JSON.stringify(geometry))
  screenWindow.set((s) => ({ ...s, geometry }))
}
