// The live accelerometer for Motion: one WebSocket to vo-status at /vo-status/live, opened while the component that
// calls this is mounted and the page is visible, with the frames kept in a LiveData for the scope to draw.
import { useEffect, useMemo, useRef, useState } from 'react'
import { client } from '../../../state/printer'
import { LiveConnection, type ConnectionState, type LiveEnv } from './live-connection'
import { LiveData } from './live-data'
import { holdMessage, resumeMessage, stopHoldMessage, tapMessage, type LivePeak, type TapState } from './live-protocol'

/** The socket's address on Moonraker's origin, which is the page's own on the printer, with a one-shot token when Moonraker gives one. */
export function liveSocketUrl(base: string, token: string) {
  const url = new URL('/vo-status/live', base)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  if (token) url.search = `?token=${encodeURIComponent(token)}`
  return url.toString()
}

export function browserLiveEnv(): LiveEnv {
  return {
    // A one-shot token proves this session when Moonraker requires logins, as the Printer screen card does.
    token: async () => (await client.call<string>('access.oneshot_token')) ?? '',
    url: (token) => liveSocketUrl(client.httpBase, token),
    socket: (url) => new WebSocket(url) as unknown as ReturnType<LiveEnv['socket']>,
    doc: document,
    setTimeout: (fn, ms) => window.setTimeout(fn, ms),
    clearTimeout: (id) => window.clearTimeout(id as number),
  }
}

export type TapResult = { state: TapState; peaks: LivePeak[]; at: number }

export type LiveAccel = {
  data: LiveData
  state: ConnectionState
  reason: string | null
  peaks: LivePeak[]
  tap: TapResult | null
  connected: boolean
  sendTap(): boolean
  resume(): boolean
  hold(axis: 'x' | 'y', freq: number): boolean
  stopHold(): boolean
  clearTap(): void
}

export function useLiveAccel(env?: () => LiveEnv): LiveAccel {
  const data = useMemo(() => new LiveData(), [])
  const [state, setState] = useState<ConnectionState>('connecting')
  const [reason, setReason] = useState<string | null>(null)
  const [peaks, setPeaks] = useState<LivePeak[]>([])
  const [tap, setTap] = useState<TapResult | null>(null)
  const conn = useRef<LiveConnection | null>(null)
  const makeEnv = useRef(env ?? browserLiveEnv)

  useEffect(() => {
    const c = new LiveConnection(makeEnv.current(), {
      frame: (f) => (f.type === 'spectrum' ? data.pushSpectrum(f) : data.pushTraces(f, performance.now())),
      text: (f) => {
        if (f.type === 'peaks') setPeaks(f.peaks)
        else if (f.type === 'tap') setTap({ state: f.state, peaks: f.peaks, at: Date.now() })
      },
      state: (s, r) => {
        setState(s)
        setReason(r)
        if (s !== 'streaming') setPeaks([])
      },
    })
    conn.current = c
    c.start()
    return () => {
      c.stop()
      conn.current = null
    }
  }, [data])

  return {
    data,
    state,
    reason,
    peaks,
    tap,
    connected: state === 'streaming',
    sendTap: () => {
      const ok = !!conn.current?.send(tapMessage())
      if (ok) setTap({ state: 'armed', peaks: [], at: Date.now() })
      return ok
    },
    resume: () => !!conn.current?.send(resumeMessage()),
    hold: (axis, freq) => !!conn.current?.send(holdMessage(axis, freq)),
    stopHold: () => !!conn.current?.send(stopHoldMessage()),
    clearTap: () => setTap(null),
  }
}
