import { describe, expect, it } from 'vitest'
// @ts-expect-error The fake printer's services, as the helper on the printer lists them.
import { SERVICES } from '../../dev/fake/notify.mjs'
import { findServices, missingFields, serviceAddress, type NotifyService } from './notify-model'

const services = SERVICES as NotifyService[]
const service = (id: string) => services.find((s) => s.id === id)!
const missing = (id: string, values: Record<string, string>) => missingFields(service(id), values)?.map((f) => f.id)

describe('a service address', () => {
  it('is made of the fields filled in', () => {
    expect(serviceAddress(service('ntfys'), { targets: 'my-printer' }, true)).toBe('ntfys://my-printer')
    expect(serviceAddress(service('tgram'), { bot_token: '123:abc/d', targets: '55, 66' }, true)).toBe('tgram://123%3Aabc%2Fd/55/66')
    expect(serviceAddress(service('mailtos'), { user: 'me', password: 'p@ss', host: 'example.com', targets: 'you@example.com' }, true)).toBe('mailtos://me:p%40ss@example.com/you%40example.com')
  })

  it('takes a host as it is copied from the browser, with its port', () => {
    const values = { host: 'http://192.168.1.5:8080/', token: 'abc' }
    expect(serviceAddress(service('gotifys'), values, false)).toBe('gotify://192.168.1.5:8080/abc')
    expect(serviceAddress(service('gotifys'), values, true)).toBe('gotifys://192.168.1.5:8080/abc')
  })

  it('waits for the fields its format needs, and a cleared field counts as empty', () => {
    expect(serviceAddress(service('tgram'), {}, true)).toBeNull()
    expect(missing('tgram', {})).toEqual(['bot_token'])
    expect(missing('discord', { webhook_id: '1', webhook_token: ' ' })).toEqual(['webhook_token'])
    expect(missing('ntfys', { user: 'me', targets: 'topic' })).toEqual(['host'])
    expect(serviceAddress(service('ntfys'), { user: ' ', targets: 'topic' }, true)).toBe('ntfys://topic')
    expect(missing('ntfys', { targets: 'topic' })).toEqual([])
  })

  it('says when the fields filled in go with no address', () => {
    expect(missingFields(service('ntfys'), { targets: 'topic', host: 'h', user: 'me', token: 'x' })).toBeNull()
  })
})

describe('finding a service', () => {
  it('offers the common ones first', () => {
    expect(findServices(services, '').slice(0, 3).map((s) => s.name)).toEqual(['ntfy', 'Discord', 'Telegram'])
    expect(findServices(services, '')).toHaveLength(services.length)
  })

  it('finds a name however it is spaced', () => {
    expect(findServices(services, 'email').map((s) => s.id)).toEqual(['mailtos'])
    expect(findServices(services, 'home assistant').map((s) => s.id)).toEqual(['hassios'])
    expect(findServices(services, 'pager')).toEqual([])
  })
})
