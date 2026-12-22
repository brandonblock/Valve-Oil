// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, button, click, render } from '../test/dom'
import type { ShareCopy, ShareState } from '../state/share-model'

// The service on the printer: its state, and how it answers a listing.
const service = vi.hoisted(() => ({ state: null as unknown as ShareState, off: false, asked: [] as string[], listed: 0 }))
const place = vi.hoisted(() => ({ sub: ['share'] as string[] }))
vi.mock('../lib/router', async (original) => ({ ...(await original<typeof import('../lib/router')>()), useSubPath: () => place.sub }))
vi.mock('../components/files/FileBrowser', async (original) => ({ ...(await original<typeof import('../components/files/FileBrowser')>()), FileBrowser: ({ root }: { root: string }) => createElement('div', { 'data-root': root }) }))
vi.mock('../components/PrintDialog', () => ({ PrintDialog: ({ filename }: { filename: string }) => createElement('div', { 'data-print': filename }) }))
const toasts = vi.hoisted(() => [] as string[])
vi.mock('../components/toast', async (original) => ({ ...(await original<typeof import('../components/toast')>()), toast: (text: string) => toasts.push(text) }))
vi.stubGlobal('fetch', async (url: string, init: { method: string; body?: string }) => {
  const route = String(url).split('/vo-shares/api/')[1]
  const body = JSON.parse(init.body ?? '{}')
  service.asked.push(route)
  const answer = (status: number, value: unknown) => new Response(JSON.stringify(value), { status })
  if (route === 'state') return answer(200, service.state)
  if (route === 'list') {
    if (service.off) return answer(502, { error: 'x', code: 'unreachable', detail: '' })
    return answer(200, { entries: [{ name: 'Clients', folder: true, size: 0, modified: 5 }, { name: 'lid.gcode', folder: false, size: 1024, modified: 6 }], more: false })
  }
  if (route === 'copy') {
    const copy: ShareCopy = { id: 1, path: body.path, file: `Share/${body.path}`, size: 1000, copied: 250, state: 'copying' }
    service.state = { ...service.state, copy }
    return answer(200, { copy })
  }
  if (route === 'cancel') {
    ended({ state: 'failed', failure: { code: 'cancelled', detail: '' } })
    return answer(200, service.state)
  }
  return answer(404, {})
})

const { printer } = await import('../state/printer')
const { FilesScreen } = await import('./Files')

const share = { kind: 'smb' as const, server: 'nas', folder: 'prints', user: '', password: false }
const ended = (changes: Partial<ShareCopy>) => (service.state = { ...service.state, copy: { ...service.state.copy!, ...changes } })
const printState = (state: string) => act(() => printer.set((s) => ({ ...s, conn: 'open', klippy: 'ready', status: { ...s.status, print_stats: { state }, idle_timeout: { state: state === 'printing' ? 'Printing' : 'Ready' } } })))
const later = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)))
async function open() {
  const { container, unmount } = render(createElement(FilesScreen))
  await later(0)
  await later(0)
  return { el: container, unmount }
}
const tabs = (el: Element) => [...el.querySelectorAll('nav.seg a')].map((a) => a.textContent)
const file = (el: Element) => [...el.querySelectorAll('button')].find((b) => b.textContent?.includes('lid.gcode'))!

beforeEach(() => {
  vi.useFakeTimers()
  Object.assign(service, { state: { share, copy: null }, off: false, asked: [] })
  place.sub = ['share']
  toasts.length = 0
  printState('standby')
  return () => vi.useRealTimers()
})

describe("Files' Share tab", () => {
  it('shows only while a share is set up and the printer is free', async () => {
    const { el, unmount } = await open()
    expect(tabs(el)).toContain('Share')
    expect(el.textContent).toContain('Clients')
    printState('printing')
    expect(tabs(el)).toEqual(expect.arrayContaining(['G-code']))
    expect(tabs(el)).not.toContain('Share')
    expect(el.querySelector('[data-root=gcodes]')).not.toBeNull()
    printState('standby')
    unmount()
    service.state = { share: null, copy: null }
    expect(tabs((await open()).el)).not.toContain('Share')
  })

  it("isn't asked about again while nothing is copied", async () => {
    await open()
    const before = service.asked.length
    await later(60_000)
    expect(service.asked.length).toBe(before)
  })

  it("says a server doesn't answer, and tries again", async () => {
    service.off = true
    const { el } = await open()
    expect(el.textContent).toContain('The server doesn’t answer.')
    service.off = false
    await click(button(el, 'Try again')!)
    await later(0)
    expect(el.textContent).not.toContain('The server doesn’t answer.')
    expect(file(el)).toBeDefined()
  })

  it('copies a file, showing how far it is, then opens the print dialog', async () => {
    const { el } = await open()
    await click(file(el))
    await later(0)
    expect(el.textContent).toContain('Copying lid')
    expect(el.querySelector('[role=progressbar]')!.getAttribute('aria-valuenow')).toBe('25')
    expect(el.querySelector('[data-print]')).toBeNull()
    ended({ copied: 1000, state: 'done' })
    await later(1000)
    expect(el.querySelector('[data-print]')!.getAttribute('data-print')).toBe('Share/lid.gcode')
    expect(el.querySelector('[role=progressbar]')).toBeNull()
  })

  it('cancels a copy without a word', async () => {
    const { el } = await open()
    await click(file(el))
    await click(button(el, 'Cancel')!)
    await later(1000)
    expect(file(el)).toBeDefined()
    expect(toasts).toEqual([])
    expect(el.querySelector('[data-print]')).toBeNull()
  })

  it('says a print that started stopped the copy', async () => {
    const { el } = await open()
    await click(file(el))
    printState('printing')
    ended({ state: 'failed', failure: { code: 'printing', detail: '' } })
    await later(1000)
    expect(toasts).toEqual(['The copy stopped because the printer started something else.'])
    expect(el.querySelector('[data-print]')).toBeNull()
  })

  it('shows a copy started before the page opened, and leaves its file unopened', async () => {
    const first = await open()
    await click(file(first.el))
    first.unmount()
    const asked = service.asked.length
    await later(5000)
    expect(service.asked.length).toBe(asked)
    const { el } = await open()
    expect(el.textContent).toContain('Copying lid')
    ended({ state: 'done' })
    await later(1000)
    expect(file(el)).toBeDefined()
    expect(el.querySelector('[data-print]')).toBeNull()
  })
})
