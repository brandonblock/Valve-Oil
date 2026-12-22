// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, button, click, render } from '../../test/dom'
import type { ShareState } from '../../state/share-model'

const service = vi.hoisted(() => ({ state: null as unknown as ShareState, refuse: null as string | null, saved: [] as unknown[] }))
vi.stubGlobal('fetch', async (url: string, init: { body?: string }) => {
  const route = String(url).split('/vo-shares/api/')[1]
  const answer = (status: number, value: unknown) => new Response(JSON.stringify(value), { status })
  if (route === 'state') return answer(200, service.state)
  const body = JSON.parse(init.body!)
  service.saved.push(body)
  if (service.refuse) return answer(502, { error: 'x', code: service.refuse, detail: '' })
  service.state = { share: { kind: body.kind, server: body.server, folder: body.folder, user: body.user ?? '', password: !!body.password }, copy: null }
  return answer(200, service.state)
})
const { NetworkShareSettings } = await import('./NetworkShare')

const open = async () => {
  const { container } = render(createElement(NetworkShareSettings))
  await act(async () => void (await new Promise((r) => setTimeout(r, 0))))
  return container
}
const field = (el: Element, label: string) => el.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)
const type = (el: Element, label: string, value: string) =>
  act(() => {
    const input = field(el, label)!
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), 'value')!.set!.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
const settle = () => act(async () => void (await new Promise((r) => setTimeout(r, 0))))

beforeEach(() => void Object.assign(service, { state: { share: null, copy: null }, refuse: null, saved: [] }))

describe('Network share settings', () => {
  it('saves a new share once it has a server and a folder', async () => {
    const el = await open()
    expect(button(el, 'Save')!.disabled).toBe(true)
    expect(button(el, 'Remove')).toBeUndefined()
    type(el, 'Server', ' nas ')
    type(el, 'Folder', 'prints')
    type(el, 'User name', 'printer')
    type(el, 'Password', 'secret')
    await click(button(el, 'Save')!)
    await settle()
    expect(service.saved).toEqual([{ kind: 'smb', server: 'nas', folder: 'prints', user: 'printer', password: 'secret' }])
    expect(field(el, 'Password')!.value).toBe('')
    expect(field(el, 'Password')!.placeholder).not.toBe('')
    expect(button(el, 'Remove')).toBeDefined()
  })

  it('asks for no user or password for NFS', async () => {
    const el = await open()
    await click(button(el, 'NFS')!)
    expect(field(el, 'User name')).toBeNull()
    expect(field(el, 'Password')).toBeNull()
  })

  it("keeps what was typed and says why the share couldn't be opened", async () => {
    service.refuse = 'signin'
    const el = await open()
    type(el, 'Server', 'nas')
    type(el, 'Folder', 'prints')
    type(el, 'Password', 'wrong')
    await click(button(el, 'Save')!)
    await settle()
    expect(el.textContent).toContain('The server refused the printer.')
    expect(field(el, 'Password')!.value).toBe('wrong')
  })

  it("stops showing the saved password once the server isn't the saved one", async () => {
    service.state = { share: { kind: 'smb', server: 'nas', folder: 'prints', user: 'printer', password: true }, copy: null }
    const el = await open()
    expect(field(el, 'Password')!.placeholder).not.toBe('')
    type(el, 'Server', 'other')
    expect(field(el, 'Password')!.placeholder).toBe('')
  })
})
