// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, render } from '../../test/dom'
import type { PrinterState } from '../../state/printer'

const data = vi.hoisted(() => ({ printer: null as unknown as PrinterState, listeners: new Set<() => void>() }))
vi.mock('../control/common', () => ({ send: vi.fn(), whileHoming: vi.fn(), useHomedAxes: () => 'xyz' }))
vi.mock('../../state/printer', async () => {
  const { useSyncExternalStore } = await vi.importActual<typeof import('react')>('react')
  const subscribe = (listener: () => void) => (data.listeners.add(listener), () => data.listeners.delete(listener))
  const usePrinter = <T,>(select: (s: PrinterState) => T) => select(useSyncExternalStore(subscribe, () => data.printer))
  return {
    usePrinter,
    useObject: (name: string) => usePrinter((s) => s.status[name] ?? {}),
    useJobActive: () => false,
    useHasCommand: (name: string) => usePrinter((s) => name in s.commands),
    printer: { get: () => data.printer },
    runGcode: vi.fn(),
  }
})

const { LevelingCard } = await import('./LevelingCard')

const pass = (off: number) => ({ probed_points: [[15, 202.5, off, 0], [375, 202.5, 0, 0]], adjustments: { stepper_z: off, stepper_z1: 0 } })
const HINT = 'Probes both sides of the bed'

function tilt(zTilt: Record<string, unknown>) {
  data.printer = {
    commands: { Z_TILT_ADJUST: '' }, settings: { z_tilt: {} }, console: [],
    status: { idle_timeout: { state: 'Ready' }, z_tilt: { applied: false, retry_tolerance: 0.05, iterations: [], ...zTilt } },
  } as unknown as PrinterState
  act(() => data.listeners.forEach((l) => l()))
}
const last = (el: Element) => el.querySelector('p b')

describe('the Z tilt result', () => {
  beforeEach(() => tilt({}))

  it('takes the hint\'s place as passes come in, and goes once Klipper has none', () => {
    const { container } = render(createElement(LevelingCard))
    expect(container.textContent).toContain(HINT)
    tilt({ iterations: [pass(0.312)] })
    expect(container.textContent).toContain('Deviation 0.312 mm')
    expect(container.textContent).toContain('Tolerance 0.050 mm')
    expect(container.textContent).not.toContain(HINT)
    expect(last(container)?.className).toBe('text-warn')
    tilt({ iterations: [pass(0.312), pass(0.021)], applied: true })
    expect(container.textContent).toContain('Deviation 0.312 → 0.021 mm')
    expect(last(container)?.className).toBe('text-good')
    // Klipper restarted.
    tilt({})
    expect(container.textContent).toContain(HINT)
  })

  it('keeps what it measured once the motors are off, without marking the bed level', () => {
    const { container } = render(createElement(LevelingCard))
    tilt({ iterations: [pass(0.021)], applied: false })
    expect(container.textContent).toContain('Deviation 0.021 mm')
    expect(last(container)?.className).toBe('text-ink')
  })

  it('shows a failed run\'s last pass', () => {
    const { container } = render(createElement(LevelingCard))
    tilt({ iterations: [pass(0.3), pass(0.4), pass(0.5)] })
    expect(container.textContent).toContain('Deviation 0.300 → 0.400 → 0.500 mm')
    expect(last(container)?.className).toBe('text-warn')
  })
})
