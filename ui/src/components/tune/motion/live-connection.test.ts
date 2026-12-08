import { describe, expect, it } from 'vitest'
import { LiveConnection, RETRY_DELAYS, type ConnectionState, type LiveEnv, type SocketLike } from './live-connection'
import { liveSocketUrl } from './live-url'

class FakeSocket implements SocketLike {
  binaryType = 'blob'
  readyState = 0
  onopen: SocketLike['onopen'] = null
  onmessage: SocketLike['onmessage'] = null
  onclose: SocketLike['onclose'] = null
  onerror: SocketLike['onerror'] = null
  sent: string[] = []
  closed = false
  constructor(public url: string) {}
  send(data: string) {
    this.sent.push(data)
  }
  close() {
    this.closed = true
    this.readyState = 3
  }
  open() {
    this.readyState = 1
    this.onopen?.({})
  }
  /** The server going away. */
  drop() {
    this.readyState = 3
    this.onclose?.({})
  }
  receive(data: unknown) {
    this.onmessage?.({ data })
  }
}

function setup({ hidden = false, token = 'tok' } = {}) {
  const sockets: FakeSocket[] = []
  const timers: { fn: () => void; ms: number; id: number }[] = []
  const listeners = new Set<() => void>()
  const doc = {
    hidden,
    addEventListener: (_: string, fn: () => void) => listeners.add(fn),
    removeEventListener: (_: string, fn: () => void) => listeners.delete(fn),
  }
  let nextId = 1
  const env: LiveEnv = {
    token: async () => token,
    url: (t) => liveSocketUrl('http://printer.local', t),
    socket: (url) => {
      const s = new FakeSocket(url)
      sockets.push(s)
      return s
    },
    doc,
    setTimeout: (fn, ms) => {
      const id = nextId++
      timers.push({ fn, ms, id })
      return id
    },
    clearTimeout: (id) => {
      const i = timers.findIndex((t) => t.id === id)
      if (i >= 0) timers.splice(i, 1)
    },
  }
  const states: ConnectionState[] = []
  const texts: unknown[] = []
  const frames: unknown[] = []
  const conn = new LiveConnection(env, { frame: (f) => frames.push(f), text: (f) => texts.push(f), state: (s) => states.push(s) })
  const setHidden = (h: boolean) => {
    doc.hidden = h
    for (const fn of [...listeners]) fn()
  }
  return { conn, sockets, timers, listeners, states, texts, frames, setHidden }
}

const flush = () => new Promise((r) => setTimeout(r, 0))

describe('live connection', () => {
  it('opens /vo-status/live with a one-shot token while Motion is shown', async () => {
    const t = setup()
    t.conn.start()
    await flush()
    expect(t.sockets).toHaveLength(1)
    expect(t.sockets[0].url).toBe('ws://printer.local/vo-status/live?token=tok')
    expect(t.sockets[0].binaryType).toBe('arraybuffer')
    expect(t.states).toEqual(['connecting'])
  })

  it('leaves the token out when Moonraker gives none', async () => {
    expect(liveSocketUrl('https://printer.local', '')).toBe('wss://printer.local/vo-status/live')
  })

  it('closes the socket when Motion is left, and doesn’t come back', async () => {
    const t = setup()
    t.conn.start()
    await flush()
    t.sockets[0].open()
    t.conn.stop()
    expect(t.sockets[0].closed).toBe(true)
    expect(t.listeners.size).toBe(0)
    expect(t.timers).toHaveLength(0)
    t.sockets[0].drop()
    await flush()
    expect(t.sockets).toHaveLength(1)
  })

  it('closes the socket while the page is hidden and opens it again when shown', async () => {
    const t = setup()
    t.conn.start()
    await flush()
    t.sockets[0].open()
    t.setHidden(true)
    expect(t.sockets[0].closed).toBe(true)
    expect(t.states.at(-1)).toBe('hidden')
    expect(t.timers).toHaveLength(0)
    t.setHidden(false)
    await flush()
    expect(t.sockets).toHaveLength(2)
    expect(t.sockets[1].closed).toBe(false)
  })

  it('doesn’t open while the page starts hidden', async () => {
    const t = setup({ hidden: true })
    t.conn.start()
    await flush()
    expect(t.sockets).toHaveLength(0)
    expect(t.states).toEqual(['hidden'])
  })

  it('reconnects with growing delays, and starts over after a message', async () => {
    const t = setup()
    t.conn.start()
    await flush()
    const delays: number[] = []
    for (let i = 0; i < 5; i++) {
      t.sockets.at(-1)!.drop()
      expect(t.states.at(-1)).toBe('offline')
      const timer = t.timers.shift()!
      delays.push(timer.ms)
      timer.fn()
      await flush()
    }
    expect(delays).toEqual([...RETRY_DELAYS, RETRY_DELAYS.at(-1)])
    t.sockets.at(-1)!.open()
    t.sockets.at(-1)!.receive('{"type":"state","state":"streaming","reason":null}')
    t.sockets.at(-1)!.drop()
    expect(t.timers[0].ms).toBe(RETRY_DELAYS[0])
  })

  it('reports vo-status’s state and passes frames on', async () => {
    const t = setup()
    t.conn.start()
    await flush()
    const s = t.sockets[0]
    s.open()
    s.receive('{"type":"state","state":"printing","reason":null}')
    s.receive('{"type":"peaks","peaks":[]}')
    s.receive('garbage')
    s.receive(new Uint8Array([2, 3, 0, 0, 0, 0, 200, 67, 0, 0, 0, 0, 0, 0, 0, 0]).buffer)
    s.receive(new Uint8Array([7]).buffer)
    expect(t.states.at(-1)).toBe('printing')
    expect(t.texts).toHaveLength(2)
    expect(t.frames).toHaveLength(1)
  })

  it('sends commands only on an open socket', async () => {
    const t = setup()
    t.conn.start()
    await flush()
    expect(t.conn.send('{"tap":true}')).toBe(false)
    t.sockets[0].open()
    expect(t.conn.send('{"tap":true}')).toBe(true)
    expect(t.sockets[0].sent).toEqual(['{"tap":true}'])
  })
})
