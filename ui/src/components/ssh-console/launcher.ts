// The part of the SSH console the app shell carries: whether the console has been opened on this page, and whether
// its window is open, for the top-bar button and Ctrl+`. Everything else, xterm.js included, loads when the console
// first opens.
import { createStore } from '../../lib/store'

export const launcher = createStore({ loaded: false, popped: false })

/** Opens or closes the pop-out window, loading the console the first time. */
export function togglePopOut() {
  launcher.set((l) => ({ ...l, loaded: true }))
  void import('./session').then(({ session, setPopped }) => setPopped(!session.get().popped))
}

/** Opens the pop-out window, loading the console the first time. */
export function openPopOut() {
  launcher.set((l) => ({ ...l, loaded: true }))
  void import('./session').then(({ setPopped }) => setPopped(true))
}
