// The live accelerometer's WebSocket to vo-status, open only while Motion is shown in a visible page. vo-status holds
// the accelerometer's lease only while a viewer is connected, so closing it here is what stops the stream.
import { decodeFrame, parseTextFrame, type LiveState, type SpectrumFrame, type TextFrame, type TracesFrame } from './live-protocol'

/** The connection as Motion shows it: vo-status's own state once it says, else where the socket is. */
export type ConnectionState = LiveState | 'connecting' | 'offline' | 'hidden'

export type SocketLike = {
  binaryType: string
  readyState: number
  onopen: ((ev: unknown) => void) | null
  onmessage: ((ev: { data: unknown }) => void) | null
  onclose: ((ev: unknown) => void) | null
  onerror: ((ev: unknown) => void) | null
  send(data: string): void
  close(): void
}

export type LiveEnv = {
  /** A Moonraker one-shot token, or '' when none is needed or Moonraker can't give one. */
  token(): Promise<string>
  url(token: string): string
  socket(url: string): SocketLike
  doc: { readonly hidden: boolean; addEventListener(type: 'visibilitychange', fn: () => void): void; removeEventListener(type: 'visibilitychange', fn: () => void): void }
  setTimeout(fn: () => void, ms: number): unknown
  clearTimeout(id: unknown): void
}

export type LiveHandlers = {
  frame(frame: SpectrumFrame | TracesFrame): void
  text(frame: TextFrame): void
  state(state: ConnectionState, reason: string | null): void
}

export const RETRY_DELAYS = [1000, 2000, 5000, 10000]
const OPEN = 1

export class LiveConnection {
  private ws: SocketLike | null = null
  private running = false
  private connecting = false
  private retry = 0
  private timer: unknown = null

  constructor(
    private env: LiveEnv,
    private on: LiveHandlers,
  ) {}

  /** Motion is shown: connect now if the page is visible, and whenever it becomes visible. */
  start() {
    if (this.running) return
    this.running = true
    this.env.doc.addEventListener('visibilitychange', this.onVisibility)
    if (this.env.doc.hidden) this.on.state('hidden', null)
    else void this.connect()
  }

  /** Motion is left: close the socket and stop reconnecting. */
  stop() {
    if (!this.running) return
    this.running = false
    this.env.doc.removeEventListener('visibilitychange', this.onVisibility)
    this.disconnect()
  }

  get open() {
    return this.ws?.readyState === OPEN
  }

  /** Sends a command; false when the socket isn't open. */
  send(message: string): boolean {
    if (!this.ws || this.ws.readyState !== OPEN) return false
    this.ws.send(message)
    return true
  }

  private onVisibility = () => {
    if (!this.running) return
    if (this.env.doc.hidden) {
      this.disconnect()
      this.on.state('hidden', null)
    } else {
      this.retry = 0
      void this.connect()
    }
  }

  private disconnect() {
    if (this.timer != null) this.env.clearTimeout(this.timer)
    this.timer = null
    const ws = this.ws
    this.ws = null
    if (ws) {
      ws.onopen = ws.onmessage = ws.onclose = ws.onerror = null
      ws.close()
    }
  }

  private async connect() {
    if (!this.running || this.env.doc.hidden || this.ws || this.connecting) return
    if (this.timer != null) this.env.clearTimeout(this.timer)
    this.timer = null
    this.connecting = true
    this.on.state('connecting', null)
    let token = ''
    try {
      token = await this.env.token()
    } catch {
      token = ''
    }
    this.connecting = false
    if (!this.running || this.env.doc.hidden || this.ws) return
    const ws = this.env.socket(this.env.url(token))
    ws.binaryType = 'arraybuffer'
    ws.onmessage = (ev) => {
      if (ws !== this.ws) return
      this.retry = 0
      const data = ev.data
      if (typeof data === 'string') {
        const frame = parseTextFrame(data)
        if (!frame) return
        if (frame.type === 'state') this.on.state(frame.state, frame.reason)
        this.on.text(frame)
      } else if (data instanceof ArrayBuffer || ArrayBuffer.isView(data)) {
        // A frame this UI can't read is dropped; the next one replaces it.
        const frame = decodeFrame(data)
        if (frame) this.on.frame(frame)
      }
    }
    ws.onclose = () => {
      if (ws !== this.ws) return
      this.ws = null
      if (!this.running) return
      this.on.state('offline', null)
      const delay = RETRY_DELAYS[Math.min(this.retry, RETRY_DELAYS.length - 1)]
      this.retry++
      this.timer = this.env.setTimeout(() => {
        this.timer = null
        void this.connect()
      }, delay)
    }
    ws.onerror = () => {}
    this.ws = ws
  }
}
