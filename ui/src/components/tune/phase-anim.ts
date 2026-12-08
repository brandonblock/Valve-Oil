// Animations for the Phase correction card: each runs once when its chart opens or on request, never loops, and is
// skipped (shown at its end) when the browser asks for reduced motion.
import { useCallback, useEffect, useRef, useState } from 'react'

export const prefersReducedMotion = () => typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

const easeInOut = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2)

/**
 * A value going from 0 to 1 over `ms` after `delayMs`, eased, run once on mount and again whenever `key` changes or
 * `replay()` is called. Under reduced motion it is 1 at once.
 */
export function useTween(ms: number, key: unknown = null, delayMs = 0, ease: (t: number) => number = easeInOut): [number, () => void, boolean] {
  const [t, setT] = useState(() => (prefersReducedMotion() ? 1 : 0))
  const [run, setRun] = useState(0)
  const [playing, setPlaying] = useState(false)
  const frame = useRef(0)
  const easing = useRef(ease)
  easing.current = ease
  useEffect(() => {
    if (prefersReducedMotion()) {
      setT(1)
      return
    }
    setT(0)
    setPlaying(true)
    let start = 0
    const step = (now: number) => {
      if (!start) start = now
      const u = Math.min(1, Math.max(0, (now - start - delayMs) / ms))
      setT(easing.current(u))
      if (u < 1) frame.current = requestAnimationFrame(step)
      else setPlaying(false)
    }
    frame.current = requestAnimationFrame(step)
    return () => {
      cancelAnimationFrame(frame.current)
      setPlaying(false)
    }
  }, [ms, delayMs, key, run])
  const replay = useCallback(() => setRun((r) => r + 1), [])
  return [t, replay, playing]
}

/** The current theme's value of a CSS custom property, read from the document. */
export function cssVar(name: string, fallback: string) {
  if (typeof document === 'undefined') return fallback
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback
}
