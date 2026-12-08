// Home, Preheat, the Box tab and its filament page with Write tag, and Files with its tabs: Home's Box strip became the
// fans, Preheat sits beside the heaters, the Box shows only the buttons that fit where a slot's filament is, and Files'
// folders moved from chips in its top row to tabs in the top bar.
import type { ReactNode } from 'react'
import {
  ArrowDownToLine,
  ArrowDownWideNarrow,
  ArrowUpFromLine,
  Check,
  ChevronRight,
  Droplets,
  Eject,
  Fan,
  Flame,
  Folder,
  Layers,
  LayoutGrid,
  List,
  Minus,
  Nfc,
  Pencil,
  Plus,
  RotateCcw,
  Scissors,
  Snowflake,
  Thermometer,
} from 'lucide-react'
import { Frame, Segments, Spool } from './main'
import { BED, CHAMBER, NOZZLE, PLANTER, STAND, Bar, Spark, Swatch, cool, hold, rise } from './parts'
import { WriteTagIcon } from '../../src/components/TagWriteDialog'

const chosen = 'bg-accent-tint! text-accent-ink! shadow-[inset_0_0_0_1.5px_var(--accent)]!'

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

// ---- Home ---------------------------------------------------------------------------------------------------------------

function HeaterTile({ h, now, target, line, vals }: { h: typeof NOZZLE; now: number; target?: number; line: string; vals: number[] }) {
  return (
    <div className={`card flex flex-col gap-1.5 p-3! ${target ? 'shadow-[inset_0_0_0_1.5px_var(--accent)]!' : ''}`}>
      <div className="flex items-center gap-2 text-[14px] font-semibold text-ink-2">
        <Swatch c={h.c} />
        {h.name}
        <span className={`ml-auto text-[13px] ${target ? 'font-semibold text-accent-ink' : 'text-ink-3'}`}>{target ? `→ ${target}°` : 'Off'}</span>
      </div>
      <div className="flex items-baseline gap-2">
        <span className="num text-[30px] leading-none font-bold">{now}°</span>
        <span className="truncate text-[13px] text-ink-2">{line}</span>
      </div>
      <Spark vals={vals} w={166} h={28} color={h.c} />
    </div>
  )
}

/** Preheat while every heater is off; Cool down once any has a target. */
function HeatTile({ heating }: { heating?: boolean }) {
  return (
    <button className={`btn h-full w-full flex-col gap-1.5! p-0! text-[15px]! ${heating ? '' : 'btn-primary'}`}>
      {heating ? <Snowflake size={26} /> : <Flame size={26} />}
      {heating ? 'Cool down' : 'Preheat'}
    </button>
  )
}

function Loaded() {
  return (
    <div className="card flex h-full flex-col gap-2 p-4!">
      <div className="section-label">Loaded</div>
      <div className="flex items-center gap-3">
        <Spool color="#f2f2f2" size={48} />
        <div className="min-w-0">
          <div className="line-clamp-2 text-[16px] leading-tight font-bold">QIDI PLA Matte</div>
          <div className="text-[13px] text-ink-2">Box 1 · 1B · T1</div>
        </div>
      </div>
      <div className="mt-1 flex flex-col gap-1">
        <div className="flex justify-between text-[13px]"><span className="num font-bold">412 g left</span><span className="text-ink-3">of 1 kg</span></div>
        <Bar pct={41} h={8} />
      </div>
      <div className="mt-auto grid grid-cols-2 gap-2">
        <button className="btn h-[44px] gap-1.5! px-0! text-[15px]!"><ArrowUpFromLine size={17} /> Unload</button>
        <button className="btn h-[44px] gap-1.5! px-0! text-[15px]!"><Eject size={17} /> Eject</button>
      </div>
    </div>
  )
}

function LastPrint() {
  return (
    <div className="card flex h-full gap-4 p-4!">
      <div className="h-full w-[150px] flex-none overflow-hidden rounded-xl bg-inset">
        <img src={PLANTER} alt="" className="mt-4 h-[150px] w-[150px]" />
      </div>
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex items-center gap-2">
          <span className="section-label">Last print</span>
          <span className="pill tone-good ml-auto">Completed</span>
        </div>
        <div className="mt-1 truncate text-[20px] font-bold">planter_ribbed</div>
        <div className="num text-[14px] text-ink-2">4 h 12 m · 38 g PLA · 0.20 mm</div>
        <div className="text-[14px] text-ink-3">2 days ago</div>
        <div className="mt-auto flex gap-2">
          <button className="btn btn-primary h-[52px] flex-[1.4] text-[16px]!"><RotateCcw size={18} /> Print again</button>
          <button className="btn h-[52px] flex-1 text-[16px]!"><Folder size={18} /> Files</button>
        </div>
      </div>
    </div>
  )
}

function FanRead({ name, pct }: { name: string; pct: number }) {
  return (
    <span className="flex items-center gap-2">
      <Fan size={17} className={pct ? 'text-accent-ink' : 'text-ink-3'} />
      <span className="text-[14px] text-ink-2">{name}</span>
      <span className={`num text-[15px] font-bold ${pct ? '' : 'text-ink-3'}`}>{pct ? `${pct}%` : 'Off'}</span>
    </span>
  )
}

/** Fans, and a Box's heat while one heats, with the time left on a timed heat. The whole strip opens Control → Fans. */
function FansStrip({ boxHeat }: { boxHeat?: boolean }) {
  return (
    <div className="card flex h-[58px] items-center gap-4 px-4!">
      <span className="section-label">Fans</span>
      <FanRead name="Part" pct={0} />
      <FanRead name="Aux" pct={40} />
      <FanRead name="Exhaust" pct={35} />
      {boxHeat ? (
        <span className="ml-auto flex items-center gap-3 border-l border-line pl-4">
          <Flame size={18} className="text-accent-ink" />
          <span className="flex flex-col leading-tight">
            <span className="num text-[14px] font-semibold whitespace-nowrap"><span className="text-accent-ink">Heating 55°</span> · 1 h 50 m</span>
            <span className="num text-[13px] whitespace-nowrap text-ink-2">Box 1 · 14% · 26 °C</span>
          </span>
        </span>
      ) : (
        <ChevronRight size={20} className="ml-auto text-ink-3" />
      )}
    </div>
  )
}

function Home({ heating, boxHeat }: { heating?: boolean; boxHeat?: boolean }) {
  return (
    <Frame tab="home" sub={heating ? 'Heating' : 'Ready'}>
      <div className="grid h-full grid-rows-[auto_1fr_auto] gap-3">
        <div className="grid grid-cols-[1fr_1fr_1fr_104px] gap-3">
          {heating ? (
            <HeaterTile h={NOZZLE} now={146} target={220} line="+38°/min" vals={rise(30, 146)} />
          ) : (
            <HeaterTile h={NOZZLE} now={41} line="−4°/min" vals={cool(130, 30, 160)} />
          )}
          {heating ? (
            <HeaterTile h={BED} now={52} target={60} line="+6°/min" vals={rise(26, 52)} />
          ) : (
            <HeaterTile h={BED} now={33} line="−1°/min" vals={cool(58, 27, 300)} />
          )}
          <HeaterTile h={CHAMBER} now={26} line="Steady" vals={hold(26, 0.15)} />
          <HeatTile heating={heating} />
        </div>
        <div className="grid min-h-0 grid-cols-[1fr_223px] gap-3">
          <LastPrint />
          <Loaded />
        </div>
        <FansStrip boxHeat={boxHeat} />
      </div>
    </Frame>
  )
}

// ---- Preheat ------------------------------------------------------------------------------------------------------------

const PRESETS = [
  { name: 'PLA', line: '220° · 60° · Aux 50%' },
  { name: 'PETG', line: '245° · 75° · Aux off' },
  { name: 'ABS', line: '260° · 100° · 50° chamber' },
  { name: 'ASA', line: '260° · 100° · 55° chamber' },
]

function Stepper({ icon, name, value, off, first }: { icon: ReactNode; name: string; value: string; off?: boolean; first?: boolean }) {
  return (
    <div className={`flex h-full items-center gap-3 px-4 ${first ? '' : 'border-t border-line'}`}>
      <span className={off ? 'text-ink-3' : 'text-accent-ink'}>{icon}</span>
      <span className="text-[17px] font-semibold">{name}</span>
      <div className="ml-auto flex items-center gap-2">
        <button className="btn h-[52px] w-[52px] p-0!" disabled={off}><Minus size={22} /></button>
        <div className={`num grid h-[52px] w-[100px] place-items-center rounded-xl bg-inset text-[24px] font-bold ${off ? 'text-ink-3' : ''}`}>{value}</div>
        <button className="btn h-[52px] w-[52px] p-0!"><Plus size={22} /></button>
      </div>
    </div>
  )
}

/** A preset fills the targets on the right; any of them can be changed before Heat, so a custom preheat is the same page. */
function Preheat() {
  return (
    <Frame tab="home" title={<Back>Preheat</Back>}>
      <div className="grid h-full grid-cols-[236px_1fr] gap-3">
        <div className="flex flex-col gap-2">
          <div className="section-label">Presets</div>
          {PRESETS.map((p) => (
            <button key={p.name} className={`btn flex-1 flex-col items-start! justify-center gap-0.5! px-4! ${p.name === 'PLA' ? chosen : ''}`}>
              <span className="text-[18px] font-bold">{p.name}</span>
              <span className={`num text-[13px] font-medium ${p.name === 'PLA' ? 'text-accent-ink' : 'text-ink-2'}`}>{p.line}</span>
            </button>
          ))}
        </div>
        <div className="flex min-h-0 flex-col gap-3">
          <div className="card flex flex-1 flex-col p-0!">
            <Stepper icon={<Flame size={20} />} name="Nozzle" value="220°" first />
            <Stepper icon={<Layers size={20} />} name="Bed" value="60°" />
            <Stepper icon={<Thermometer size={20} />} name="Chamber" value="Off" off />
            <Stepper icon={<Fan size={20} />} name="Aux fan" value="50%" />
          </div>
          <div className="flex gap-3">
            <button className="btn h-[56px] px-5! text-[16px]!"><Snowflake size={18} /> Cool down</button>
            <button className="btn btn-primary h-[56px] flex-1 text-[17px]!"><Flame size={19} /> Heat</button>
          </div>
        </div>
      </div>
    </Frame>
  )
}

// ---- Box ----------------------------------------------------------------------------------------------------------------

const SLOTS = [
  { label: '1A', type: 'PLA', brand: 'QIDI', name: 'QIDI PLA Matte', color: '#2b2f36', tool: 'T0', rfid: true },
  { label: '1B', type: 'PLA', brand: 'QIDI', name: 'QIDI PLA Matte', color: '#f2f2f2', tool: 'T1', loaded: true, rfid: true },
  { label: '1C', type: 'PETG', brand: 'Polymaker', name: 'Polymaker PolyLite PETG', color: '#f2803a', tool: 'T2' },
  { label: '1D', type: '', brand: '', name: '', color: '', tool: 'T3' },
]

function Act({ icon, children, primary }: { icon: ReactNode; children: ReactNode; primary?: boolean }) {
  return <button className={`btn h-[52px] gap-1.5! px-0! text-[15px]! ${primary ? 'btn-primary' : ''}`}>{icon} {children}</button>
}

/** At the toolhead: Unload or Eject. In the Box: Load or Eject. Cut only for the filament at the toolhead. */
function BoxScreen({ sel }: { sel: number }) {
  const s = SLOTS[sel]
  const acts = s.loaded
    ? [
        <Act key="u" icon={<ArrowUpFromLine size={18} />}>Unload</Act>,
        <Act key="e" icon={<Eject size={18} />}>Eject</Act>,
        <Act key="c" icon={<Scissors size={18} />}>Cut</Act>,
      ]
    : [
        <Act key="l" icon={<ArrowDownToLine size={18} />} primary>Load</Act>,
        <Act key="e" icon={<Eject size={18} />}>Eject</Act>,
      ]
  acts.push(<Act key="r" icon={<Nfc size={18} />}>Read tag</Act>, <Act key="f" icon={<Pencil size={18} />}>Filament</Act>)
  return (
    <Frame tab="box" sub="Ready">
      <div className="flex h-full flex-col gap-3">
        <div className="flex items-center gap-3">
          <div className="seg">
            <button className={`h-[40px]! px-4! text-[15px]! ${chosen}`}>Box 1</button>
            <button className="h-[40px]! px-4! text-[15px]!">Box 2</button>
          </div>
          <span className="num flex items-center gap-1.5 text-[15px] text-ink-2"><Droplets size={17} /> 14% · 26 °C</span>
          <div className="card flex h-[46px] flex-1 items-center gap-2.5 px-2.5! py-0!">
            <Spool size={30} empty />
            <div className="leading-tight">
              <div className="section-label text-[10px]!">External spool</div>
              <div className="text-[14px] text-ink-2">Not set</div>
            </div>
          </div>
          <button className="btn h-[46px] px-4! text-[15px]!"><Flame size={18} /> Heat</button>
        </div>
        <div className="grid grid-cols-4 gap-3">
          {SLOTS.map((x, i) => (
            <div key={x.label} className={`card flex flex-col items-center gap-1 px-2! py-2.5! ${i === sel ? 'shadow-[inset_0_0_0_2px_var(--accent)]!' : ''}`}>
              <Spool color={x.color} size={62} empty={!x.type} label={x.label} />
              <div className="flex items-center gap-1 text-[16px] font-bold">
                {x.type || 'Empty'}
                {x.rfid && <Nfc size={14} className="text-ink-3" />}
              </div>
              <div className="h-[18px] truncate text-[13px] text-ink-2">{x.brand}</div>
              <div className="flex gap-1">
                <span className="pill text-[12px]!">{x.tool}</span>
                {x.loaded && <span className="pill tone-accent text-[12px]!">Loaded</span>}
              </div>
            </div>
          ))}
        </div>
        <div className="card flex min-h-0 flex-1 flex-col gap-2 p-3!">
          <div className="section-label">Box 1 · {s.label} · {s.tool}{s.loaded ? ' · loaded' : ''}</div>
          <button className="-mt-1 flex items-center gap-2 text-[19px] font-bold">{s.name} <Pencil size={16} className="text-ink-3" /></button>
          <div className="-mt-1 text-[14px] text-ink-2">{s.loaded ? 'Nozzle 190–230 °C · Heat up to 50 °C · Set from the spool’s tag' : 'Nozzle 230–260 °C · Heat up to 65 °C · Set by hand'}</div>
          <div className={`mt-auto grid gap-2 ${acts.length === 5 ? 'grid-cols-5' : 'grid-cols-4'}`}>{acts}</div>
        </div>
      </div>
    </Frame>
  )
}

// ---- Filament edit with Write tag ---------------------------------------------------------------------------------------

const MATERIALS = ['PLA', 'PETG', 'ABS', 'ASA', 'PA', 'PC', 'PLA-CF', 'TPU']
const BRANDS = ['QIDI', 'Bambu Lab', 'Elegoo', 'eSUN', 'Generic', 'More']
const NAMES = ['PLA Basic', 'PLA Matte', 'PLA Rapido']
const COLORS = ['#f2f2f2', '#8b1e2d', '#e34948', '#ff6f61', '#f5801f', '#b87333', '#8b5a3c', '#d4a72c']

function Chip({ children, on }: { children: ReactNode; on?: boolean }) {
  return <button className={`btn h-[48px] flex-1 px-0! text-[16px]! ${on ? 'tool-on' : ''}`}>{children}</button>
}

function SlotEdit({ writing }: { writing?: boolean }) {
  return (
    <Frame tab="box" title={<Back>Box 1 · 1B filament</Back>}>
      <div className="flex h-full flex-col gap-2">
        <div className="section-label">Material</div>
        <div className="flex gap-2">{MATERIALS.map((m) => <Chip key={m} on={m === 'PLA'}>{m}</Chip>)}</div>
        <div className="section-label mt-1">Brand</div>
        <div className="flex gap-2">{BRANDS.map((b) => <Chip key={b} on={b === 'QIDI'}>{b}</Chip>)}</div>
        <div className="section-label mt-1">Filament</div>
        <div className="flex gap-2">{NAMES.map((n) => <Chip key={n} on={n === 'PLA Matte'}>{n}</Chip>)}</div>
        <div className="section-label mt-1">Color</div>
        <div className="flex gap-2">
          {COLORS.map((c) => (
            <button key={c} className={`grid h-[44px] flex-1 place-items-center rounded-xl ${c === '#f2f2f2' ? 'shadow-[0_0_0_2px_var(--page),0_0_0_4px_var(--accent)]' : 'shadow-[inset_0_0_0_1px_rgb(255_255_255/0.12)]'}`} style={{ background: c }}>
              {c === '#f2f2f2' && <Check size={20} className="text-[#222]" />}
            </button>
          ))}
          <button className="btn h-[44px] w-[70px] p-0!"><ChevronRight size={20} /></button>
        </div>
        <div className="mt-auto flex items-center gap-2">
          <button className="btn h-[52px] px-4! text-[15px]!"><Nfc size={18} /> Read tag</button>
          <button className="btn h-[52px] px-4! text-[15px]!"><WriteTagIcon size={18} /> Write tag</button>
          <div className="ml-auto flex items-center gap-2 text-[15px] font-semibold"><Spool color="#f2f2f2" size={34} /> QIDI PLA Matte</div>
          <button className="btn btn-primary h-[52px] w-[130px] text-[16px]!">Save</button>
        </div>
      </div>
      {writing && (
        <div className="absolute inset-0 grid place-items-center bg-[rgb(0_0_0/0.6)]">
          <div className="card flex w-[500px] flex-col gap-3 p-5!">
            <div className="flex items-center gap-3">
              <Spool color="#f2f2f2" size={48} />
              <div className="min-w-0">
                <div className="section-label">Write tag · Box 1 · 1B</div>
                <div className="text-[19px] font-bold">QIDI PLA Matte · White</div>
              </div>
            </div>
            <div className="text-[15px] text-ink-2">Filament is fed from this slot, so the Box can’t turn the spool. Turn it slowly backward by hand for up to a minute.</div>
            <div className="flex flex-col gap-1">
              <div className="flex justify-between text-[13px]"><span className="font-semibold text-accent-ink">Turn the spool slowly backward by hand…</span><span className="num text-ink-3">38 s left</span></div>
              <Bar pct={37} h={8} />
            </div>
            <button className="btn h-[52px] text-[16px]!">Hide</button>
          </div>
        </div>
      )}
    </Frame>
  )
}

// ---- Files --------------------------------------------------------------------------------------------------------------

const FILES = [
  { name: 'headphone_stand', time: '4 h 46 m', fil: 'PLA', state: 'Printed 2×', thumb: STAND, color: '#f2f2f2' },
  { name: 'planter_ribbed', time: '4 h 12 m', fil: 'PLA', state: 'Printed', thumb: PLANTER, color: '#5aa469' },
  { name: 'cable_clip_x8', time: '38 m', fil: 'PETG', state: 'New', thumb: STAND, color: '#f2803a' },
  { name: 'drawer_divider_long_version_v3', time: '2 h 05 m', fil: 'PLA +1', state: 'Cancelled', thumb: PLANTER, color: '#2b2f36' },
  { name: 'gridfinity_bin_2x3', time: '1 h 22 m', fil: 'PLA', state: 'New', thumb: PLANTER, color: '#3f82cf' },
  { name: 'phone_dock', time: '3 h 10 m', fil: 'PETG', state: 'Failed', thumb: STAND, color: '#c94558' },
]
const FOLDERS = [
  { name: 'Calibration', line: 'Folder · changed 2 days ago' },
  { name: 'Customer orders', line: 'Folder · changed 10 days ago' },
  { name: 'Gridfinity', line: 'Folder · changed 5 days ago' },
  { name: 'Spares', line: 'Folder · changed 11/15/2026' },
]
const tone = (st: string) => (st === 'New' ? 'tone-accent' : st === 'Failed' ? 'tone-bad' : st === 'Cancelled' ? 'tone-warn' : '')

/** Files, Folders, and USB (only while a drive is in) in the top bar, as Control's tabs; sort and view beside them. */
function FilesFrame({ tab, usb = true, grid, children }: { tab: 'files' | 'folders' | 'usb'; usb?: boolean; grid?: boolean; children: ReactNode }) {
  return (
    <Frame
      tab="files"
      title={
        <div className="flex items-center gap-2">
          <Segments
            value={tab}
            options={[
              { value: 'files', label: <>Files</> },
              { value: 'folders', label: <>Folders</> },
              ...(usb ? [{ value: 'usb' as const, label: <>USB</> }] : []),
            ]}
          />
          <button className="btn ml-auto h-[40px] px-3! text-[15px]!"><ArrowDownWideNarrow size={18} /> Newest</button>
          <div className="seg">
            <button className={`h-[38px]! w-[42px] justify-center p-0! ${grid ? chosen : ''}`}><LayoutGrid size={18} /></button>
            <button className={`h-[38px]! w-[42px] justify-center p-0! ${grid ? '' : chosen}`}><List size={18} /></button>
          </div>
        </div>
      }
    >
      {children}
    </Frame>
  )
}

function FilesList({ usb }: { usb?: boolean }) {
  return (
    <FilesFrame tab="files" usb={usb}>
      <div className="card flex h-full flex-col overflow-hidden p-0!">
        {FILES.map((f, i) => (
          <div key={f.name} className={`flex h-[66px] flex-none items-center gap-3 px-3 ${i ? 'border-t border-line' : ''}`}>
            <div className="grid h-[52px] w-[52px] flex-none place-items-center rounded-lg bg-inset"><img src={f.thumb} alt="" className="h-[46px] w-[46px]" /></div>
            <div className="min-w-0 flex-1">
              <div className="truncate text-[16px] font-bold">{f.name}</div>
              <div className="num flex items-center gap-1.5 text-[13px] text-ink-2">
                <span className="inline-block h-[10px] w-[10px] rounded-full" style={{ background: f.color }} />
                {f.fil} · {f.time}
              </div>
            </div>
            {f.state && <span className={`pill ${tone(f.state)} text-[13px]!`}>{f.state}</span>}
            <ChevronRight size={20} className="text-ink-3" />
          </div>
        ))}
      </div>
    </FilesFrame>
  )
}

function FilesGrid() {
  return (
    <FilesFrame tab="files" grid>
      <div className="grid h-full grid-cols-[repeat(4,minmax(0,1fr))] gap-3 overflow-hidden">
        {FILES.map((f) => (
          <div key={f.name} className="card flex min-w-0 flex-col gap-1.5 p-2!">
            <div className="relative grid h-[150px] place-items-center rounded-xl bg-inset">
              <img src={f.thumb} alt="" className="h-[130px] w-[130px]" />
              {f.state && <span className={`pill ${tone(f.state)} absolute top-1.5 left-1.5 text-[12px]!`}>{f.state}</span>}
            </div>
            <div className="truncate px-1 text-[15px] leading-tight font-bold">{f.name}</div>
            <div className="num flex items-center gap-1.5 px-1 text-[13px] text-ink-2">
              <span className="inline-block h-[10px] w-[10px] rounded-full" style={{ background: f.color }} />
              {f.fil} · {f.time}
            </div>
          </div>
        ))}
      </div>
    </FilesFrame>
  )
}

function FilesFolders() {
  return (
    <FilesFrame tab="folders">
      <div className="card flex flex-col overflow-hidden p-0!">
        {FOLDERS.map((f, i) => (
          <div key={f.name} className={`flex h-[66px] flex-none items-center gap-3 px-3 ${i ? 'border-t border-line' : ''}`}>
            <div className="grid h-[52px] w-[52px] flex-none place-items-center rounded-lg bg-inset text-accent-ink"><Folder size={26} /></div>
            <div className="min-w-0 flex-1">
              <div className="truncate text-[16px] font-bold">{f.name}</div>
              <div className="num text-[13px] text-ink-2">{f.line}</div>
            </div>
            <ChevronRight size={20} className="text-ink-3" />
          </div>
        ))}
      </div>
    </FilesFrame>
  )
}

export const HOME_BOX_FILES: Record<string, () => ReactNode> = {
  home: () => <Home boxHeat />,
  'home-heating': () => <Home heating />,
  preheat: Preheat,
  box: () => <BoxScreen sel={1} />,
  'box-at-slot': () => <BoxScreen sel={2} />,
  'box-slot-edit': () => <SlotEdit />,
  'tag-write': () => <SlotEdit writing />,
  'files-grid': FilesGrid,
  'files-list': () => <FilesList usb />,
  'files-no-usb': () => <FilesList usb={false} />,
  'files-folders': FilesFolders,
}
