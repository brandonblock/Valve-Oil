// The screensaver: what the VO screen shows between prints once it has slept for the idle time. Off turns the backlight
// off, Clock is the approved standby, and the rest are the fun ones: the printer's logo drifting, recent prints, the
// Box's spools, the printer's lifetime numbers, and G-code from the last print falling.
import type { ReactNode } from 'react'
import { Check, ChevronRight, Droplets, Pencil, Power } from 'lucide-react'
import { STAND } from './parts'
import { Back, Chip, Row, SettingsFrame, Standby, chosen } from './system'
import { Frame } from './main'

const PALETTE = ['#f0b158', '#c94558', '#30a6a6', '#3f82cf', '#8b5ec9', '#3ea35f', '#d161a2', '#6f819b']

/** Every screensaver draws on black, as standby does, edge to edge. */
function Black({ children }: { children: ReactNode }) {
  return (
    <div className="relative h-[480px] w-[800px] overflow-hidden bg-[#000] text-ink" style={{ fontSize: 15 }}>
      {children}
    </div>
  )
}

// ---- Off --------------------------------------------------------------------------------------------------------------

function Off() {
  return <Black>{null}</Black>
}

// ---- Logo: the printer's icon and name drift, bouncing off the edges, and take the next accent at each bounce --------

function Logo() {
  // Mid-drift, a little right of centre and low, just after a bounce into the teal.
  const color = PALETTE[2]
  return (
    <Black>
      <div className="absolute flex items-center gap-4" style={{ left: 318, top: 262 }}>
        <span className="grid h-[92px] w-[92px] place-items-center rounded-[26px]" style={{ background: `color-mix(in srgb, ${color} 16%, transparent)`, boxShadow: `inset 0 0 0 1.5px color-mix(in srgb, ${color} 55%, transparent)` }}>
          <img src="/favicon.svg" alt="" width={32} height={56} />
        </span>
        <div className="leading-tight">
          <div className="text-[38px] font-bold" style={{ color }}>QIDI Max 4</div>
          <div className="num text-[19px] font-semibold text-ink-3">14:32 · Ready</div>
        </div>
      </div>
    </Black>
  )
}

// ---- Gallery: recent finished prints, one at a time, slowly zooming, with a line that fills until the next ----------

function Gallery() {
  return (
    <Black>
      <div className="absolute inset-0" style={{ background: 'radial-gradient(520px 380px at 250px 240px, rgb(255 255 255 / 0.07), transparent 70%)' }} />
      <img src={STAND} alt="" className="absolute" style={{ left: 40, top: 30, width: 420, height: 420 }} />
      <div className="absolute flex w-[300px] flex-col" style={{ left: 470, top: 120 }}>
        <div className="section-label">Printed 2 days ago</div>
        <div className="mt-1 text-[34px] leading-[1.1] font-bold">Phone stand v3</div>
        <div className="mt-4 flex items-center gap-2.5 text-[17px] text-ink-2">
          <span className="inline-block h-[14px] w-[14px] rounded-full shadow-[inset_0_0_0_1px_rgb(255_255_255/0.25)]" style={{ background: '#f2f2f2' }} />
          QIDI PLA Matte White
        </div>
        <div className="num mt-1.5 text-[17px] text-ink-2">2 h 14 m · 18.4 g</div>
      </div>
      <div className="absolute right-8 bottom-7 left-[470px] flex items-center gap-3">
        <div className="h-[3px] flex-1 overflow-hidden rounded-full bg-[rgb(255_255_255/0.1)]"><div className="h-full w-[62%] bg-accent" /></div>
        <span className="num text-[14px] font-semibold text-ink-3">3 of 12</span>
      </div>
    </Black>
  )
}

// ---- Spools: the Box's spools in their colors, each turning slowly, with each Box's air -----------------------------

const SHELF = [
  {
    box: 1,
    air: '14% · 26 °C',
    slots: [
      { label: '1A', kind: 'PLA', brand: 'QIDI', color: '#2b2f36' },
      { label: '1B', kind: 'PLA', brand: 'QIDI', color: '#f2f2f2', loaded: true },
      { label: '1C', kind: 'PETG', brand: 'Polymaker', color: '#f2803a' },
      { label: '1D', kind: '', brand: '', color: '' },
    ],
  },
  {
    box: 2,
    air: '19% · 25 °C',
    slots: [
      { label: '2A', kind: 'PLA', brand: 'Bambu Lab', color: '#3f82cf' },
      { label: '2B', kind: 'PETG', brand: 'QIDI', color: '#3ea35f' },
      { label: '2C', kind: 'ASA', brand: 'Polymaker', color: '#c94558' },
      { label: '2D', kind: 'PLA', brand: 'Elegoo', color: '#8b5ec9' },
    ],
  },
]

/** A spool face-on: its flange, the filament wound on it, and a hub with three windows that show it turning. */
function ShelfSpool({ color, size, turn, loaded }: { color: string; size: number; turn: number; loaded?: boolean }) {
  const r = size / 2
  const empty = !color
  return (
    <svg width={size + 12} height={size + 12} viewBox={`${-r - 6} ${-r - 6} ${size + 12} ${size + 12}`} className="flex-none overflow-visible">
      {loaded && <circle r={r + 4} fill="none" stroke="var(--accent)" strokeWidth={2.5} />}
      <circle r={r} fill="#15181d" stroke="#2a2f37" strokeWidth={1.5} />
      {empty ? (
        <circle r={r * 0.78} fill="none" stroke="#3a4049" strokeWidth={1.5} strokeDasharray="5 6" />
      ) : (
        <>
          <circle r={r * 0.84} fill={color} />
          <circle r={r * 0.84} fill="url(#shelf-sheen)" />
          {[0.5, 0.58, 0.66, 0.74].map((k) => (
            <circle key={k} r={r * k} fill="none" stroke={parseInt(color.slice(1), 16) > 0x999999 ? '#0002' : '#fff2'} />
          ))}
        </>
      )}
      <g transform={`rotate(${turn})`}>
        <circle r={r * 0.38} fill="#20242b" stroke="#2f353e" />
        {[0, 120, 240].map((a) => (
          <path key={a} transform={`rotate(${a})`} d={`M ${r * 0.14} ${-r * 0.07} A ${r * 0.3} ${r * 0.3} 0 0 1 ${r * 0.27} ${r * 0.1} L ${r * 0.16} ${r * 0.06} A ${r * 0.18} ${r * 0.18} 0 0 0 ${r * 0.1} ${-r * 0.04} Z`} fill="#000" />
        ))}
        <circle r={r * 0.08} fill="#000" stroke="#2f353e" />
      </g>
    </svg>
  )
}

function Spools() {
  return (
    <Black>
      <svg width="0" height="0" className="absolute">
        <defs>
          <radialGradient id="shelf-sheen" cx=".35" cy=".3" r=".8">
            <stop offset="0" stopColor="#fff" stopOpacity=".28" />
            <stop offset=".6" stopColor="#fff" stopOpacity="0" />
          </radialGradient>
        </defs>
      </svg>
      <div className="absolute inset-x-8 top-6 bottom-6 flex flex-col justify-between">
        {SHELF.map((b, bi) => (
          <div key={b.box}>
            <div className="mb-2 flex items-center gap-3">
              <span className="section-label">Box {b.box}</span>
              <span className="h-px flex-1 bg-[rgb(255_255_255/0.08)]" />
              <span className="num flex items-center gap-1.5 text-[14px] text-ink-3"><Droplets size={14} /> {b.air}</span>
            </div>
            <div className="grid grid-cols-4">
              {b.slots.map((s, i) => (
                <div key={s.label} className="flex flex-col items-center gap-1.5">
                  <ShelfSpool color={s.color} size={122} turn={(bi * 4 + i) * 37} loaded={s.loaded} />
                  <div className="flex items-baseline gap-2">
                    <span className="num text-[13px] font-bold text-ink-3">{s.label}</span>
                    <span className={`text-[16px] font-bold ${s.kind ? '' : 'text-ink-3'}`}>{s.kind || 'Empty'}</span>
                    {s.brand && <span className="text-[14px] text-ink-2">{s.brand}</span>}
                  </div>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </Black>
  )
}

// ---- Stats: the printer's history in big numbers, a few pages that fade from one to the next ------------------------

function Big({ v, unit, k }: { v: string; unit: string; k: string }) {
  return (
    <div className="flex flex-col items-center">
      <div className="num text-[66px] leading-none font-bold tracking-[-0.02em]">
        {v}
        {unit && <span className="ml-1 text-[24px] font-semibold text-accent">{unit}</span>}
      </div>
      <div className="mt-2 text-[16px] font-semibold text-ink-3">{k}</div>
    </div>
  )
}

function Stats() {
  const week = [3.2, 5.8, 0, 7.4, 9.1, 2.6, 6.3]
  const max = Math.max(...week)
  return (
    <Black>
      <div className="absolute inset-x-0 top-9 text-center">
        <span className="section-label">QIDI Max 4 · since March 2026</span>
      </div>
      <div className="absolute inset-x-6 top-[116px] grid grid-cols-3">
        <Big v="1,284" unit="h" k="printed" />
        <Big v="21.4" unit="kg" k="of filament" />
        <Big v="612" unit="" k="prints finished" />
      </div>
      <div className="absolute inset-x-[140px] bottom-[62px] flex items-end gap-4">
        <div className="flex h-[84px] flex-1 items-end gap-2.5">
          {week.map((h, i) => (
            <div key={i} className="flex flex-1 flex-col items-center gap-1.5">
              <div className={`w-full rounded-t-[5px] ${i === 6 ? 'bg-accent' : 'bg-[rgb(255_255_255/0.16)]'}`} style={{ height: Math.max(3, (h / max) * 62) }} />
              <span className={`text-[12px] font-semibold ${i === 6 ? 'text-accent-ink' : 'text-ink-3'}`}>{['T', 'F', 'S', 'S', 'M', 'T', 'W'][i]}</span>
            </div>
          ))}
        </div>
        <div className="w-[150px] pb-5 leading-tight">
          <div className="num text-[26px] font-bold">34 h</div>
          <div className="text-[14px] text-ink-3">this week</div>
        </div>
      </div>
    </Black>
  )
}

// ---- Rain: lines of the last print's G-code fall in columns, the newest bright, the rest fading behind -------------

/** A small deterministic generator, so the mockup draws the same rain every time. */
function rng(seed: number) {
  let s = seed >>> 0
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0
    return s / 2 ** 32
  }
}

function gcodeLine(r: () => number) {
  const x = (60 + r() * 200).toFixed(3)
  const y = (40 + r() * 220).toFixed(3)
  const e = (0.008 + r() * 0.06).toFixed(5).slice(1)
  const k = r()
  if (k < 0.58) return `G1 X${x} Y${y} E${e}`
  if (k < 0.7) return `G1 X${x} Y${y} F${[3000, 6000, 9000, 12000][Math.floor(r() * 4)]}`
  if (k < 0.78) return `G0 F21000 X${x} Y${y}`
  if (k < 0.84) return [';TYPE:Outer wall', ';TYPE:Inner wall', ';TYPE:Sparse infill', ';TYPE:Top surface', ';TYPE:Bridge'][Math.floor(r() * 5)]
  if (k < 0.88) return `G1 E-.8 F2100`
  if (k < 0.91) return `M106 S${Math.floor(r() * 255)}`
  if (k < 0.94) return `G1 Z${(0.2 * Math.floor(1 + r() * 140)).toFixed(1)} F600`
  if (k < 0.97) return `;LAYER_CHANGE`
  return `M204 S${[5000, 8000, 10000][Math.floor(r() * 3)]}`
}

const COLUMNS = [
  { x: 12, head: 318, len: 16 },
  { x: 12, head: 470, len: 3 },
  { x: 210, head: 150, len: 9 },
  { x: 210, head: 462, len: 7 },
  { x: 408, head: 430, len: 23 },
  { x: 606, head: 250, len: 13 },
  { x: 606, head: 470, len: 2 },
]

function Rain() {
  const step = 18
  return (
    <Black>
      {COLUMNS.map((c, ci) => {
        const r = rng(ci * 7919 + 17)
        const lines = Array.from({ length: c.len }, () => gcodeLine(r))
        return (
          <div key={ci} className="absolute font-mono text-[12px] whitespace-pre" style={{ left: c.x, top: 0 }}>
            {lines.map((l, i) => {
              const head = i === c.len - 1
              const age = (c.len - 1 - i) / c.len
              const y = c.head - (c.len - 1 - i) * step
              if (y < -step || y > 480) return null
              return (
                <div
                  key={i}
                  className="absolute"
                  style={{
                    top: y,
                    color: head ? '#fff6e6' : 'var(--accent)',
                    opacity: head ? 1 : Math.max(0.06, 0.85 * (1 - age) ** 1.6),
                    textShadow: head ? '0 0 10px var(--accent), 0 0 2px var(--accent)' : undefined,
                    fontWeight: head ? 700 : 500,
                  }}
                >
                  {l}
                </div>
              )
            })}
          </div>
        )
      })}
      <div className="absolute right-5 bottom-4 flex items-baseline gap-3 rounded-lg bg-[rgb(0_0_0/0.75)] px-2 py-1">
        <span className="text-[13px] text-ink-3">phone_stand_v3.gcode</span>
        <span className="num text-[15px] font-semibold text-ink-2">14:32</span>
      </div>
    </Black>
  )
}

// ---- Settings → Screen, with the screensaver -------------------------------------------------------------------------

/** A screensaver drawn small, as its own 800x480 frame scaled down. */
function Preview({ id, w }: { id: Saver; w: number }) {
  const k = w / 800
  const S = SAVERS.find((s) => s.id === id)!.draw
  return (
    <div className="relative flex-none overflow-hidden rounded-[10px] bg-[#000] shadow-[inset_0_0_0_1px_var(--line)]" style={{ width: w, height: 480 * k }}>
      <div className="absolute top-0 left-0 origin-top-left" style={{ transform: `scale(${k})` }}>
        <S />
      </div>
    </div>
  )
}

function SettingsScreenSaver() {
  return (
    <SettingsFrame pane="screen">
      <div className="card p-0!">
        <Row tight first name="Brightness">
          <div className="relative h-[44px] w-[250px]">
            <div className="absolute top-1/2 h-[10px] w-full -translate-y-1/2 rounded-full bg-inset" />
            <div className="absolute top-1/2 h-[10px] w-[70%] -translate-y-1/2 rounded-full bg-accent" />
            <div className="absolute top-1/2 left-[70%] h-[34px] w-[34px] -translate-x-1/2 -translate-y-1/2 rounded-full border-[3px] border-accent bg-page" />
          </div>
        </Row>
        <Row tight name="Sleep when idle">
          <div className="flex gap-1.5">{['Never', '5 m', '10 m', '30 m'].map((v) => <Chip key={v} on={v === '10 m'} className="h-[44px]! px-3!">{v}</Chip>)}</div>
        </Row>
        <Row tight name="Screensaver">
          <button className="btn h-[48px] gap-3! py-0! pr-3! pl-1.5! text-[16px]!">
            <Preview id="rain" w={60} />
            Rain
            <ChevronRight size={18} className="text-ink-3" />
          </button>
        </Row>
        <Row tight name="Touchscreen app">
          <div className="seg">
            <button className={`h-[44px]! px-4! text-[15px]! ${chosen}`}>Valve Oil</button>
            <button className="h-[44px]! px-4! text-[15px]!">QIDI's app</button>
          </div>
        </Row>
      </div>
      <div className="card p-0!">
        <Row tight first name="Printer name">
          <div className="flex items-center gap-2">
            <span className="grid h-[48px] w-[48px] place-items-center rounded-xl bg-inset"><img src="/favicon.svg" alt="" width={18} height={32} /></span>
            <button className="btn h-[48px] min-w-[200px] justify-between! px-4! text-[16px]!">QIDI Max 4 <Pencil size={17} className="text-ink-3" /></button>
          </div>
        </Row>
        <Row tight name="Accent color">
          <div className="flex gap-1.5">
            {PALETTE.map((c, i) => (
              <button key={c} className={`grid h-[44px] w-[44px] place-items-center rounded-xl ${i === 0 ? 'shadow-[0_0_0_2px_var(--surface),0_0_0_4px_var(--ink)]' : ''}`} style={{ background: c }}>
                {i === 0 && <Check size={20} className="text-[#1b1407]" />}
              </button>
            ))}
          </div>
        </Row>
      </div>
    </SettingsFrame>
  )
}

/** Choosing the screensaver: each one drawn small as it looks, the chosen one ringed. */
function Picker() {
  return (
    <Frame tab="settings" title={<Back>Screensaver</Back>}>
      <div className="grid h-full grid-cols-4 content-center gap-3">
        {SAVERS.map((s) => {
          const on = s.id === 'rain'
          return (
            <button key={s.id} className={`card flex flex-col items-stretch gap-2 p-2! text-left ${on ? 'bg-accent-tint! shadow-[inset_0_0_0_2px_var(--accent)]!' : ''}`}>
              <Preview id={s.id} w={147} />
              <span className={`flex items-center gap-1.5 px-1 text-[16px] font-semibold ${on ? 'text-accent-ink' : ''}`}>
                {s.id === 'off' && <Power size={15} className="text-ink-3" />}
                {s.label}
                {on && <Check size={17} className="ml-auto" />}
              </span>
            </button>
          )
        })}
      </div>
    </Frame>
  )
}

type Saver = 'off' | 'clock' | 'logo' | 'gallery' | 'spools' | 'stats' | 'rain'
const SAVERS: { id: Saver; label: string; draw: () => ReactNode }[] = [
  { id: 'off', label: 'Off', draw: Off },
  { id: 'clock', label: 'Clock', draw: () => <Standby /> },
  { id: 'logo', label: 'Logo', draw: Logo },
  { id: 'gallery', label: 'Gallery', draw: Gallery },
  { id: 'spools', label: 'Spools', draw: Spools },
  { id: 'stats', label: 'Stats', draw: Stats },
  { id: 'rain', label: 'Rain', draw: Rain },
]

export const SCREENSAVER: Record<string, () => ReactNode> = {
  'settings-screen-saver': SettingsScreenSaver,
  'screensaver-picker': Picker,
  'saver-logo': Logo,
  'saver-gallery': Gallery,
  'saver-spools': Spools,
  'saver-stats': Stats,
  'saver-rain': Rain,
}
