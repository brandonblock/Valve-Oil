// Box, Settings, Klipper stopped, and the idle standby screen. Each offers what VO UI offers for it (BoxDeck, SlotPanel,
// FilamentDialog, HeaterDialog, Settings, Updates, Network, KlippyStrip); the touchscreen settings are VO UI's to add first.
import type { ReactNode } from 'react'
import {
  ArrowDownToLine,
  ArrowUpFromLine,
  Check,
  Delete,
  Droplets,
  Eye,
  Flame,
  Info,
  Lock,
  Monitor,
  Nfc,
  Pencil,
  RefreshCw,
  Router,
  Scissors,
  TriangleAlert,
  Wifi,
  WifiHigh,
  WifiLow,
} from 'lucide-react'
import { Frame, Segments, Spool } from './main'
import { Bar } from './parts'

function Back({ children }: { children: ReactNode }) {
  return (
    <div className="flex items-center gap-2">
      <button className="btn h-[38px] w-[44px] p-0!">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="m12 19-7-7 7-7" /><path d="M19 12H5" /></svg>
      </button>
      <div className="min-w-0 truncate text-[18px] font-bold">{children}</div>
    </div>
  )
}

function Toggle({ on }: { on: boolean }) {
  return (
    <span className={`relative inline-block h-[32px] w-[56px] flex-none rounded-full ${on ? 'bg-accent' : 'bg-inset shadow-[inset_0_0_0_1px_var(--line-strong)]'}`}>
      <span className={`absolute top-[4px] h-[24px] w-[24px] rounded-full ${on ? 'left-[28px] bg-[#1b1407]' : 'left-[4px] bg-ink-3'}`} />
    </span>
  )
}

const chosen = 'bg-accent-tint! text-accent-ink! shadow-[inset_0_0_0_1.5px_var(--accent)]!'

function Chip({ children, on, className = '' }: { children: ReactNode; on?: boolean; className?: string }) {
  return <button className={`btn h-[48px] px-4! text-[16px]! ${on ? 'tool-on' : ''} ${className}`}>{children}</button>
}

// ---- Box --------------------------------------------------------------------------------------------------------------------

const SLOTS = [
  { label: '1A', type: 'PLA', brand: 'QIDI', name: 'PLA Matte', color: '#2b2f36', tools: 'T0', rfid: true },
  { label: '1B', type: 'PLA', brand: 'QIDI', name: 'PLA Matte', color: '#f2f2f2', tools: 'T1', loaded: true, rfid: true },
  { label: '1C', type: 'PETG', brand: 'Polymaker', name: 'PolyLite PETG', color: '#f2803a', tools: 'T2' },
  { label: '1D', type: '', brand: '', name: '', color: '', tools: 'T3' },
]

export function BoxScreen() {
  const sel = SLOTS[1]
  return (
    <Frame tab="box" sub="Ready">
      <div className="flex h-full flex-col gap-3">
        <div className="flex items-center gap-3">
          <div className="seg">
            <button className={`h-[40px]! px-4! text-[15px]! ${chosen}`}>Box 1</button>
            <button className="h-[40px]! px-4! text-[15px]!">Box 2</button>
          </div>
          <span className="num flex items-center gap-1.5 text-[15px] text-ink-2"><Droplets size={17} /> 14% · 26 °C</span>
          <button className="btn ml-auto h-[44px] px-4! text-[15px]!"><Flame size={18} /> Dry or heat</button>
        </div>
        <div className="grid grid-cols-4 gap-3">
          {SLOTS.map((s) => (
            <div key={s.label} className={`card flex flex-col items-center gap-1 px-2! py-2.5! ${s === sel ? 'shadow-[inset_0_0_0_2px_var(--accent)]!' : ''}`}>
              <Spool color={s.color} size={62} empty={!s.type} label={s.label} />
              <div className="flex items-center gap-1 text-[16px] font-bold">
                {s.type || 'Empty'}
                {s.rfid && <Nfc size={14} className="text-ink-3" />}
              </div>
              <div className="h-[18px] truncate text-[13px] text-ink-2">{s.brand}</div>
              <div className="flex gap-1">
                <span className="pill text-[12px]!">{s.tools}</span>
                {s.loaded && <span className="pill tone-accent text-[12px]!">Loaded</span>}
              </div>
            </div>
          ))}
        </div>
        <div className="card flex min-h-0 flex-1 flex-col gap-2 p-3!">
          <div className="flex items-start gap-3">
            <div className="min-w-0 flex-1">
              <div className="section-label">Box 1 · 1B · T1 · loaded</div>
              <button className="flex items-center gap-2 text-[19px] font-bold">QIDI PLA Matte <Pencil size={16} className="text-ink-3" /></button>
              <div className="text-[14px] text-ink-2">Nozzle 190–230 °C · Set from the spool's tag · Auto-reload with 1A</div>
            </div>
          </div>
          <div className="mt-auto grid grid-cols-5 gap-2">
            <button className="btn h-[52px] text-[15px]!"><ArrowDownToLine size={18} /> Load</button>
            <button className="btn h-[52px] text-[15px]!"><ArrowUpFromLine size={18} /> Unload</button>
            <button className="btn h-[52px] text-[15px]!"><Scissors size={18} /> Cut</button>
            <button className="btn h-[52px] text-[15px]!"><Nfc size={18} /> Read tag</button>
            <button className="btn h-[52px] text-[15px]!"><Pencil size={18} /> Filament</button>
          </div>
        </div>
      </div>
    </Frame>
  )
}

const MATERIALS = ['PLA', 'PETG', 'ABS', 'ASA', 'TPU', 'PLA-CF', 'PA', 'PC']
const BRANDS = ['QIDI', 'Bambu Lab', 'Polymaker', 'eSUN', 'Elegoo', 'More']
const COLORS = ['#f2f2f2', '#2b2f36', '#8a8f98', '#c94558', '#e34948', '#f2803a', '#f0b158', '#f5d547', '#9bc53d', '#3ea35f', '#30a6a6', '#3f82cf', '#2a3f8f', '#8b5ec9', '#d161a2', '#a0522d', '#d8c3a5', '#6b4f3a']

export function SlotEdit() {
  return (
    <Frame tab="box" title={<Back>Box 1 · 1B filament</Back>}>
      <div className="flex h-full flex-col gap-2.5">
        <div className="section-label">Material</div>
        <div className="flex gap-2">{MATERIALS.map((m) => <Chip key={m} on={m === 'PLA'} className="flex-1 px-0!">{m}</Chip>)}</div>
        <div className="section-label mt-1">Brand</div>
        <div className="flex gap-2">{BRANDS.map((b) => <Chip key={b} on={b === 'QIDI'} className="flex-1 px-0!">{b}</Chip>)}</div>
        <div className="section-label mt-1">Color</div>
        <div className="grid grid-cols-9 gap-2">
          {COLORS.map((c) => (
            <button key={c} className={`grid h-[44px] place-items-center rounded-xl ${c === '#f2f2f2' ? 'shadow-[0_0_0_2px_var(--page),0_0_0_4px_var(--accent)]' : 'shadow-[inset_0_0_0_1px_rgb(255_255_255/0.12)]'}`} style={{ background: c }}>
              {c === '#f2f2f2' && <Check size={20} className="text-[#222]" />}
            </button>
          ))}
        </div>
        <div className="mt-auto flex gap-3">
          <button className="btn h-[52px] px-5! text-[15px]!"><Nfc size={18} /> Read tag</button>
          <div className="ml-auto flex items-center gap-2 text-[15px] font-semibold"><Spool color="#f2f2f2" size={34} /> QIDI PLA Matte</div>
          <button className="btn btn-primary h-[52px] w-[140px] text-[16px]!">Save</button>
        </div>
      </div>
    </Frame>
  )
}

export function BoxDry() {
  return (
    <Frame tab="box" title={<Back>Box 1 heater</Back>}>
      <div className="grid h-full grid-cols-[1fr_220px] gap-3">
        <div className="card flex flex-col gap-3 p-4!">
          <div className="seg self-start">
            <button className={`h-[44px]! px-5! text-[16px]! ${chosen}`}>Dry</button>
            <button className="h-[44px]! px-5! text-[16px]!">Heat</button>
          </div>
          <div className="section-label">Temperature</div>
          <div className="flex gap-2">{[40, 45, 50, 55, 60, 65].map((t) => <Chip key={t} on={t === 55} className="flex-1 px-0!">{t}°</Chip>)}</div>
          <div className="section-label">Time</div>
          <div className="flex items-center gap-2">
            {[4, 8, 12, 24].map((h) => <Chip key={h} on={h === 8} className="flex-1 px-0!">{h} h</Chip>)}
          </div>
          <button className="btn btn-primary mt-auto h-[56px] text-[17px]!"><Flame size={20} /> Dry 8 h at 55 °C</button>
        </div>
        <div className="card flex flex-col gap-3 p-4!">
          <div className="section-label">Box 1 now</div>
          <div className="num text-[34px] leading-none font-bold">26°</div>
          <div className="num flex items-center gap-1.5 text-[18px] font-bold"><Droplets size={18} className="text-ink-3" /> 14%</div>
          <div className="text-[14px] text-ink-2">The spools turn every 5 minutes while drying.</div>
          <div className="mt-auto text-[13px] text-ink-3">Drying is for between prints. Heat keeps the Box warm during one.</div>
        </div>
      </div>
    </Frame>
  )
}

export function BoxDrying() {
  return (
    <Frame tab="box" title={<Back>Box 1 heater</Back>}>
      <div className="card flex h-full flex-col gap-4 p-5!">
        <div className="flex items-baseline gap-3">
          <span className="text-[22px] font-bold">Drying at 55 °C</span>
          <span className="text-[15px] text-ink-2">The spools turn every 5 minutes</span>
        </div>
        <div className="grid grid-cols-3 gap-3">
          <div className="rounded-xl bg-inset p-3"><div className="section-label">Box</div><div className="num text-[30px] font-bold">54°</div></div>
          <div className="rounded-xl bg-inset p-3"><div className="section-label">Humidity</div><div className="num text-[30px] font-bold">9%</div></div>
          <div className="rounded-xl bg-inset p-3"><div className="section-label">Left</div><div className="num text-[30px] font-bold">1 h 50 m</div></div>
        </div>
        <Bar pct={77} h={12} />
        <div className="text-[15px] text-ink-2">Ends at 16:22</div>
        <button className="btn btn-danger mt-auto h-[56px] text-[17px]!">Stop drying</button>
      </div>
    </Frame>
  )
}

// ---- Settings ------------------------------------------------------------------------------------------------------------------

type Pane = 'screen' | 'updates' | 'network' | 'about'
const PANES: { id: Pane; label: string; icon: ReactNode }[] = [
  { id: 'screen', label: 'Screen', icon: <Monitor size={17} /> },
  { id: 'updates', label: 'Updates', icon: <RefreshCw size={17} /> },
  { id: 'network', label: 'Network', icon: <Wifi size={17} /> },
  { id: 'about', label: 'About', icon: <Info size={17} /> },
]

function SettingsFrame({ pane, children }: { pane: Pane; children: ReactNode }) {
  return (
    <Frame tab="settings" title={<Segments value={pane} options={PANES.map((p) => ({ value: p.id, label: <>{p.icon}{p.label}</> }))} />}>
      <div className="flex h-full min-w-0 flex-col gap-3">{children}</div>
    </Frame>
  )
}

function Row({ name, sub, children, first, tight }: { name: string; sub?: string; children: ReactNode; first?: boolean; tight?: boolean }) {
  return (
    <div className={`flex ${tight ? 'min-h-[60px]' : 'min-h-[68px]'} items-center gap-3 px-4 py-1.5 ${first ? '' : 'border-t border-line'}`}>
      <div className="min-w-0 flex-1">
        <div className="text-[16px] font-semibold">{name}</div>
        {sub && <div className="text-[13px] text-ink-3">{sub}</div>}
      </div>
      {children}
    </div>
  )
}

export function SettingsScreen() {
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
        <Row tight name="Touchscreen app">
          <div className="seg">
            <button className={`h-[44px]! px-4! text-[15px]! ${chosen}`}>Valve Oil</button>
            <button className="h-[44px]! px-4! text-[15px]!">QIDI's app</button>
          </div>
        </Row>
      </div>
      <div className="card p-0!">
        <Row tight first name="Printer name">
          <button className="btn h-[48px] min-w-[200px] justify-between! px-4! text-[16px]!">QIDI Max 4 <Pencil size={17} className="text-ink-3" /></button>
        </Row>
        <Row tight name="Accent color">
          <div className="flex gap-1.5">
            {['#f0b158', '#c94558', '#30a6a6', '#3f82cf', '#8b5ec9', '#3ea35f', '#d161a2', '#6f819b'].map((c, i) => (
              <button key={c} className={`grid h-[44px] w-[44px] place-items-center rounded-xl ${i === 0 ? 'shadow-[0_0_0_2px_var(--surface),0_0_0_4px_var(--ink)]' : ''}`} style={{ background: c }}>
                {i === 0 && <Check size={20} className="text-[#1b1407]" />}
              </button>
            ))}
          </div>
        </Row>
        <Row tight name="Icon" sub="Change it in Valve Oil UI → Settings → General">
          <span className="grid h-[48px] w-[48px] place-items-center rounded-xl bg-inset"><img src="/favicon.svg" alt="" width={18} height={32} /></span>
        </Row>
      </div>
    </SettingsFrame>
  )
}

export function SettingsUpdates() {
  return (
    <SettingsFrame pane="updates">
      <div className="card flex items-center gap-4 p-4!">
        <div className="min-w-0 flex-1">
          <div className="section-label">Valve Oil</div>
          <div className="num text-[22px] font-bold">26.12.06.1</div>
          <div className="text-[14px] text-good">Up to date · checked 10 minutes ago</div>
        </div>
        <button className="btn h-[52px] px-4! text-[15px]!"><RefreshCw size={18} /> Check now</button>
      </div>
      <div className="card p-0!">
        <Row first name="Automatic updates" sub="Between 02:00 and 06:00"><Toggle on /></Row>
        <Row name="Experimental updates"><Toggle on={false} /></Row>
      </div>
      <button className="btn btn-danger mt-auto h-[52px] text-[15px]!">Uninstall Valve Oil</button>
    </SettingsFrame>
  )
}

const NETS = [
  { ssid: 'Workshop', current: true, lock: true, bars: 3, band: '5 GHz' },
  { ssid: 'Workshop-2G', lock: true, bars: 3, band: '2.4 GHz' },
  { ssid: 'Neighbors Wifi', lock: true, bars: 1, band: '2.4 GHz' },
  { ssid: 'Guest', lock: false, bars: 2, band: '2.4 GHz' },
]

export function SettingsNetwork() {
  return (
    <SettingsFrame pane="network">
      <div className="card flex items-center gap-3 px-4! py-3!">
        <Router size={22} className="text-ink-2" />
        <div className="min-w-0 flex-1">
          <div className="text-[16px] font-bold">Workshop</div>
          <div className="num text-[13px] text-ink-2">Wi-Fi · 192.168.1.166</div>
        </div>
        <button className="btn h-[48px] px-4! text-[15px]!"><RefreshCw size={18} /> Scan</button>
      </div>
      <div className="card flex flex-col p-0!">
        {NETS.map((n, i) => (
          <div key={n.ssid} className={`flex h-[62px] items-center gap-3 px-4 ${i ? 'border-t border-line' : ''}`}>
            {n.bars === 3 ? <Wifi size={20} /> : n.bars === 2 ? <WifiHigh size={20} /> : <WifiLow size={20} />}
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[16px] font-semibold">{n.ssid}</span>
              <span className="text-[12px] text-ink-3">{n.band}</span>
            </span>
            {n.lock && <Lock size={15} className="text-ink-3" />}
            {n.current ? <span className="pill tone-good">Current</span> : <button className="btn h-[44px] px-4! text-[15px]!">Join</button>}
          </div>
        ))}
      </div>
    </SettingsFrame>
  )
}

const KEYS = ['qwertyuiop', 'asdfghjkl', 'zxcvbnm']

export function NameEdit() {
  return <Keyboard title="Printer name" value="QIDI Max 4" action="Save" />
}

export function WifiJoin() {
  return <Keyboard title="Join Workshop-2G" value="••••••••" action="Join" secret />
}

function Keyboard({ title, value, action, secret }: { title: string; value: string; action: string; secret?: boolean }) {
  return (
    <Frame tab="settings" title={<Back>{title}</Back>}>
      <div className="flex h-full flex-col gap-2.5">
        <div className="flex items-center gap-2">
          <div className="num flex h-[52px] flex-1 items-center rounded-xl bg-inset px-4 text-[20px] font-semibold shadow-[inset_0_0_0_1.5px_var(--accent)]">
            {value}<span className="text-accent-ink">▏</span>
          </div>
          {secret && <button className="btn h-[52px] w-[56px] p-0!"><Eye size={20} /></button>}
          <button className="btn btn-primary h-[52px] w-[110px] text-[16px]!">{action}</button>
        </div>
        <div className="flex flex-1 flex-col gap-1.5">
          {KEYS.map((row, r) => (
            <div key={row} className="flex flex-1 justify-center gap-1.5">
              {r === 2 && <button className="btn h-full w-[84px] p-0! text-[15px]!">⇧</button>}
              {row.split('').map((k) => <button key={k} className="btn h-full w-[62px] p-0! text-[20px]!">{k}</button>)}
              {r === 2 && <button className="btn h-full w-[84px] p-0!"><Delete size={20} /></button>}
            </div>
          ))}
          <div className="flex flex-1 justify-center gap-1.5">
            <button className="btn h-full w-[96px] p-0! text-[15px]!">123 #</button>
            <button className="btn h-full flex-1 p-0! text-[15px]!">space</button>
          </div>
        </div>
      </div>
    </Frame>
  )
}

// ---- Klipper stopped --------------------------------------------------------------------------------------------------------------

export function KlipperStopped() {
  return (
    <Frame tab="home" sub={<span className="text-bad">Klipper stopped</span>}>
      <div className="card flex h-full flex-col gap-3 p-5! shadow-[inset_0_0_0_1.5px_var(--red)]!">
        <div className="flex items-center gap-3">
          <span className="grid h-[48px] w-[48px] place-items-center rounded-xl bg-bad-tint text-bad"><TriangleAlert size={26} /></span>
          <div>
            <div className="text-[22px] font-bold">Klipper stopped</div>
            <div className="text-[14px] text-ink-2">The printer won't move or heat until Klipper restarts.</div>
          </div>
        </div>
        <div className="rounded-xl bg-inset p-4 font-mono text-[15px] leading-snug">
          MCU 'mcu' shutdown: Timer too close
          <div className="mt-1 text-ink-3">This often indicates the host computer is overloaded. Check for other processes consuming excessive CPU time, high swap usage, disk errors, overheating, unstable voltage, or similar system problems on the host computer.</div>
        </div>
        <div className="mt-auto grid grid-cols-2 gap-3">
          <button className="btn btn-primary h-[60px] text-[17px]!"><RefreshCw size={20} /> Firmware restart</button>
          <button className="btn h-[60px] text-[17px]!">Restart Klipper</button>
        </div>
      </div>
    </Frame>
  )
}

// ---- Standby, only between prints -----------------------------------------------------------------------------------------------

export function Standby({ icon }: { icon?: boolean }) {
  return (
    <div className="relative grid h-[480px] w-[800px] place-items-center bg-[#000] text-ink" style={{ fontSize: 15 }}>
      <div className="flex flex-col items-center gap-3">
        <div className="flex items-center gap-3 text-[20px] font-semibold text-ink-2">
          {icon ? <img src="/dev/vo-screen/icon-sample.svg" alt="" width={34} height={34} /> : <img src="/favicon.svg" alt="" width={18} height={32} />}
          QIDI Max 4
        </div>
        <div className="num text-[120px] leading-none font-bold text-ink">14:32</div>
        <div className="num text-[17px] text-ink-3">Nozzle 26° · Bed 25° · Chamber 24°</div>
      </div>
      <div className="absolute bottom-6 text-[14px] text-ink-3">Tap to wake</div>
    </div>
  )
}

