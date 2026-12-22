// @vitest-environment happy-dom
import { createElement } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, button, click, render } from '../../test/dom'

const started = vi.hoisted(() => [] as boolean[])
vi.mock('../../state/uninstall', async (original) => ({
  ...(await original<typeof import('../../state/uninstall')>()),
  startUninstall: async (keep: boolean) => void started.push(keep),
}))

import { valveOil } from '../../state/valve-oil'
import { parseVoStatus } from '../../qidi/vo-status'
import { UninstallRow } from './Uninstall'

beforeEach(() => {
  vi.useFakeTimers()
  started.length = 0
})
afterEach(() => vi.useRealTimers())

it('uninstalls only once Yes, Uninstall is held until it fills', async () => {
  const s = { ...valveOil.get(), status: parseVoStatus({ schema: 1, busy: false, job: null, uninstall: { allowed: true, blocked_by: [] } }) }
  const { container } = render(createElement(UninstallRow, { s }))
  const body = container.ownerDocument.body
  await click(button(body, 'Uninstall')!)
  expect(body.textContent).toContain('Are you really sure')
  const yes = () => button(body, 'Yes, Uninstall hold')
  const pointer = (type: string) => act(() => void yes()!.dispatchEvent(new Event(type, { bubbles: true })))

  // A click, and letting go early.
  await click(yes()!)
  pointer('pointerdown')
  act(() => void vi.advanceTimersByTime(1100))
  pointer('pointerup')
  act(() => void vi.advanceTimersByTime(5000))
  expect(started).toEqual([])
  expect(yes()).toBeDefined()

  pointer('pointerdown')
  act(() => void vi.advanceTimersByTime(1200))
  expect(started).toEqual([false])
  expect(yes()).toBeUndefined()
})
