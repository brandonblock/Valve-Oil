// The print flow on the VO screen: Files, the print setup, the start, Tune, paused after a runout, finished, the cancel
// question, and a heater's chart. Each offers what VO UI's version offers (PrintDialog, TunePanel, RunoutContinue, the
// Home job card), drawn for the panel.
import type { ReactNode } from 'react'
import {
  ArrowDownWideNarrow,
  ArrowLeft,
  Check,
  ChevronDown,
  ChevronRight,
  Circle,
  Folder,
  HardDrive,
  LayoutGrid,
  List,
  LoaderCircle,
  Play,
  RotateCcw,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import { Frame, Spool } from './main'
import { BED, CHAMBER, ColSpark, NOZZLE, PLANTER, PrintTitle, STAND, Spark, Stat, Swatch, ThumbFill, cool, hold, rise } from './parts'

// ---- Files --------------------------------------------------------------------------------------------------------------

const FILES = [
  { name: 'headphone_stand', time: '4 h 46 m', fil: 'PLA', state: 'Printed 2×', thumb: STAND, color: '#f2f2f2' },
  { name: 'planter_ribbed', time: '4 h 12 m', fil: 'PLA', state: 'Printed', thumb: PLANTER, color: '#5aa469' },
  { name: 'cable_clip_x8', time: '38 m', fil: 'PETG', state: 'New', thumb: STAND, color: '#f2803a' },
  { name: 'drawer_divider_long_version_v3', time: '2 h 05 m', fil: 'PLA +1', state: 'Cancelled', thumb: PLANTER, color: '#2b2f36' },
  { name: 'gridfinity_bin_2x3', time: '1 h 22 m', fil: 'PLA', state: 'New', thumb: PLANTER, color: '#3f82cf' },
  { name: 'phone_dock', time: '3 h 10 m', fil: 'PETG', state: 'Failed', thumb: STAND, color: '#c94558' },
]

const tone = (st: string) => (st === 'New' ? 'tone-accent' : st === 'Failed' ? 'tone-bad' : st === 'Cancelled' ? 'tone-warn' : '')

function FilesBar({ view }: { view: 'grid' | 'list' }) {
  return (
    <div className="flex items-center gap-2">
      <button className="btn h-[48px] px-3! text-[15px]! tool-on"><Folder size={18} /> All files</button>
      <button className="btn h-[48px] px-3! text-[15px]!"><Folder size={18} /> Calibration</button>
      <button className="btn h-[48px] px-3! text-[15px]!"><HardDrive size={18} /> USB</button>
      <button className="btn ml-auto h-[48px] px-3! text-[15px]!"><ArrowDownWideNarrow size={18} /> Newest</button>
      <div className="seg">
        <button className={`h-[40px]! w-[44px] justify-center p-0! ${view === 'grid' ? 'bg-accent-tint! text-accent-ink! shadow-[inset_0_0_0_1.5px_var(--accent)]!' : ''}`}><LayoutGrid size={18} /></button>
        <button className={`h-[40px]! w-[44px] justify-center p-0! ${view === 'list' ? 'bg-accent-tint! text-accent-ink! shadow-[inset_0_0_0_1.5px_var(--accent)]!' : ''}`}><List size={18} /></button>
      </div>
    </div>
  )
}

export function FilesGrid() {
  return (
    <Frame tab="files" sub="Ready">
      <div className="flex h-full flex-col gap-3">
        <FilesBar view="grid" />
        <div className="grid min-h-0 flex-1 grid-cols-[repeat(4,minmax(0,1fr))] gap-3 overflow-hidden">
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
      </div>
    </Frame>
  )
}

export function FilesList() {
  return (
    <Frame tab="files" sub="Ready">
      <div className="flex h-full flex-col gap-3">
        <FilesBar view="list" />
        <div className="card flex min-h-0 flex-1 flex-col overflow-hidden p-0!">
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
      </div>
    </Frame>
  )
}

// ---- Print setup ---------------------------------------------------------------------------------------------------------

function Back({ children }: { children: ReactNode }) {
  return (
    <div className="flex items-center gap-2">
      <button className="btn h-[38px] w-[44px] p-0!"><ArrowLeft size={20} /></button>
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

function SlotChoice({ label, name, color, on }: { label: string; name: string; color: string; on?: boolean }) {
  return (
    <button className={`btn h-[52px] flex-1 justify-start! gap-2! px-2.5! ${on ? 'tool-on' : ''}`}>
      <Spool color={color} size={30} />
      <span className="flex min-w-0 flex-col items-start leading-tight">
        <span className="text-[15px] font-bold">{label}</span>
        <span className="truncate text-[12px] text-ink-2">{name}</span>
      </span>
    </button>
  )
}

export function PrintSetup() {
  return (
    <Frame tab="files" title={<Back>headphone_stand</Back>}>
      <div className="grid h-full grid-cols-[220px_1fr] gap-3">
        <div className="card flex flex-col gap-2 p-3!">
          <div className="grid h-[150px] place-items-center rounded-xl bg-inset"><img src={STAND} alt="" className="h-[140px] w-[140px]" /></div>
          <div className="grid grid-cols-2 gap-x-2 gap-y-1.5">
            <Stat k="Time" v="4 h 46 m" />
            <Stat k="Filament" v="122 g" />
            <Stat k="Layer" v="0.20 mm" />
            <Stat k="Slicer" v="Orca" />
          </div>
          <button className="btn btn-primary mt-auto h-[56px] text-[17px]!"><Play size={20} /> Start print</button>
        </div>
        <div className="flex min-w-0 flex-col gap-3">
          <div className="card flex flex-col gap-2.5 p-3!">
            <div className="flex items-center gap-3">
              <span className="text-[16px] font-bold">Use QIDI Box</span>
              <span className="ml-auto"><Toggle on /></span>
            </div>
            {[
              { t: 'T0', type: 'PLA', color: '#f2f2f2', slots: [['1B', 'QIDI PLA Matte', '#f2f2f2', true], ['1A', 'QIDI PLA Matte', '#2b2f36']] },
              { t: 'T1', type: 'PETG', color: '#f2803a', slots: [['1C', 'Polymaker PETG', '#f2803a', true]] },
            ].map((r) => (
              <div key={r.t} className="flex items-center gap-2">
                <span className="flex w-[92px] flex-none items-center gap-1.5 text-[14px] font-semibold whitespace-nowrap">
                  <span className="inline-block h-[12px] w-[12px] rounded-full" style={{ background: r.color }} />
                  {r.t} · {r.type}
                </span>
                {r.slots.map(([l, n, c, on]) => <SlotChoice key={l as string} label={l as string} name={n as string} color={c as string} on={on as boolean} />)}
                {r.slots.length < 2 && <span className="flex-1" />}
              </div>
            ))}
          </div>
          <div className="card flex flex-col gap-0 p-0!">
            <div className="flex h-[64px] items-center gap-3 px-3">
              <span className="text-[16px] font-bold">Bed mesh</span>
              <button className="btn ml-auto h-[48px] min-w-[240px] justify-between! px-3! text-[15px]!">Measure the print's area <ChevronDown size={18} /></button>
            </div>
            <div className="flex h-[64px] items-center gap-3 border-t border-line px-3">
              <span className="text-[16px] font-bold">Polar cooler</span>
              <span className="ml-auto"><Toggle on={false} /></span>
            </div>
          </div>
          <div className="px-1 text-[13px] text-ink-3">For this print only. The printer's settings stay as they are.</div>
        </div>
      </div>
    </Frame>
  )
}

// ---- The start (a proposal: VO UI has no start stages yet) -----------------------------------------------------------------

const STAGES: [string, 'done' | 'now' | 'next', string?][] = [
  ['Heating the bed', 'done', '60°'],
  ['Homing', 'done'],
  ['Cleaning the nozzle', 'done'],
  ['Leveling', 'now', 'Point 3 of 9'],
  ['Bed mesh', 'next'],
  ['Heating the nozzle', 'next', 'To 250°'],
  ['Prime line', 'next'],
]

export function PrintStart() {
  return (
    <Frame tab="home" sub="Starting · leveling" progress={0}>
      <div className="grid h-full grid-cols-[1fr_232px] gap-3">
        <div className="card flex flex-col gap-3 p-4!">
          <PrintTitle />
          <div className="flex min-h-0 flex-1 gap-4">
            <div className="grid h-[150px] w-[150px] flex-none place-items-center rounded-xl bg-inset"><img src={STAND} alt="" className="h-[140px] w-[140px] opacity-40 grayscale" /></div>
            <div className="flex min-w-0 flex-1 flex-col gap-[5px]">
              {STAGES.map(([name, st, note]) => (
                <div key={name} className={`flex items-center gap-2 rounded-lg px-2 ${st === 'now' ? 'h-[34px] bg-accent-tint shadow-[inset_0_0_0_1.5px_var(--accent)]' : 'h-[26px]'}`}>
                  {st === 'done' ? <Check size={17} className="text-good" /> : st === 'now' ? <LoaderCircle size={17} className="text-accent-ink" /> : <Circle size={15} className="text-ink-3" />}
                  <span className={`text-[15px] ${st === 'now' ? 'font-bold text-accent-ink' : st === 'done' ? 'text-ink-2' : 'text-ink-3'}`}>{name}</span>
                  {note && <span className="ml-auto truncate text-[13px] text-ink-3">{note}</span>}
                </div>
              ))}
            </div>
          </div>
          <div className="mt-auto grid grid-cols-2 gap-3">
            <button className="btn h-[52px] text-[16px]!"><SlidersHorizontal size={20} /> Tune</button>
            <button className="btn btn-danger h-[52px] text-[16px]!"><X size={20} /> Cancel</button>
          </div>
        </div>
        <div className="[&>div]:h-full"><ColSpark starting /></div>
      </div>
    </Frame>
  )
}

// ---- Tune ----------------------------------------------------------------------------------------------------------------------

function StepRow({ name, value, sub, first, swatch }: { name: string; value: string; sub?: string; first?: boolean; swatch?: string }) {
  return (
    <div className={`flex h-[64px] items-center gap-2 px-3 ${first ? '' : 'border-t border-line'}`}>
      {swatch && <Swatch c={swatch} />}
      <span className="flex min-w-0 flex-1 flex-col leading-tight">
        <span className="truncate text-[15px] font-semibold">{name}</span>
        {sub && <span className="num text-[13px] text-ink-3">{sub}</span>}
      </span>
      <button className="btn h-[52px] w-[52px] p-0! text-[22px]!">−</button>
      <div className="num grid h-[52px] w-[86px] place-items-center rounded-xl bg-inset text-[20px] font-bold">{value}</div>
      <button className="btn h-[52px] w-[52px] p-0! text-[22px]!">+</button>
    </div>
  )
}

export function Tune() {
  return (
    <Frame tab="home" title={<Back>Tune · headphone_stand</Back>} progress={47}>
      <div className="grid h-full grid-cols-2 gap-3">
        <div className="card p-0!">
          <StepRow first name="Nozzle" sub="now 250°" value="250°" swatch={NOZZLE.c} />
          <StepRow name="Bed" sub="now 60°" value="60°" swatch={BED.c} />
          <StepRow name="Chamber" sub="now 38°" value="Off" swatch={CHAMBER.c} />
          <StepRow name="Speed" value="100%" />
          <StepRow name="Flow" value="100%" />
          <StepRow name="Z offset" sub="step 0.005" value="−0.020" />
        </div>
        <div className="flex min-w-0 flex-col gap-3">
          <div className="card p-0!">
            <StepRow first name="Part fan" value="80%" />
            <StepRow name="Aux fan" value="40%" />
            <StepRow name="Exhaust fan" value="Off" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <button className="btn h-[56px] flex-col gap-0! text-[15px]!">Objects<span className="text-[12px] text-ink-3">3 on the plate</span></button>
            <button className="btn h-[56px] flex-col gap-0! text-[15px]!">Pause at layer<span className="text-[12px] text-ink-3">Off</span></button>
          </div>
          <div className="mt-auto flex items-center gap-2">
            <span className="section-label">Z step</span>
            {['0.005', '0.01', '0.05'].map((v) => <button key={v} className={`btn h-[48px] flex-1 text-[15px]! ${v === '0.005' ? 'tool-on' : ''}`}>{v}</button>)}
          </div>
        </div>
      </div>
    </Frame>
  )
}

// ---- Paused after a runout ---------------------------------------------------------------------------------------------------

export function Runout() {
  return (
    <Frame tab="home" sub={<span className="text-warn">Paused · 1B ran out</span>} progress={47}>
      <div className="grid h-full grid-cols-[1fr_232px] gap-3">
        <div className="card flex flex-col gap-3 p-4!">
          <div className="flex items-start gap-3">
            <Spool color="#f2f2f2" size={44} />
            <div className="min-w-0 flex-1">
              <div className="text-[20px] font-bold">1B ran out</div>
              <div className="text-[14px] text-ink-2">Continue from another loaded slot, or load a new spool into 1B and continue from it.</div>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <button className="btn btn-primary h-[64px] justify-start! gap-2.5! px-3!">
              <Spool color="#f2f2f2" size={36} />
              <span className="flex flex-col items-start leading-tight"><span className="text-[15px] font-bold">1A</span><span className="text-[12px] opacity-80">Same filament</span></span>
            </button>
            <button className="btn h-[64px] justify-start! gap-2.5! px-3!">
              <Spool color="#2b2f36" size={36} />
              <span className="flex flex-col items-start leading-tight"><span className="text-[15px] font-bold">1D</span><span className="text-[12px] text-ink-2">Elegoo PLA</span></span>
            </button>
            <button className="btn h-[64px] justify-start! gap-2.5! px-3!">
              <Spool color="#f2803a" size={36} />
              <span className="flex flex-col items-start leading-tight"><span className="text-[15px] font-bold">1C</span><span className="text-[12px] text-ink-2">Polymaker PETG</span></span>
            </button>
          </div>
          <div className="mt-auto grid grid-cols-3 gap-3">
            <button className="btn h-[52px] flex-col gap-0! text-[16px]!"><span className="flex items-center gap-1.5"><Play size={18} /> Resume</span><span className="text-[11px] text-ink-3">tries 1B again</span></button>
            <button className="btn h-[52px] text-[16px]!"><SlidersHorizontal size={20} /> Tune</button>
            <button className="btn btn-danger h-[52px] text-[16px]!"><X size={20} /> Cancel</button>
          </div>
        </div>
        <div className="[&>div]:h-full"><ColSpark /></div>
      </div>
    </Frame>
  )
}

// ---- Finished ------------------------------------------------------------------------------------------------------------------

export function Finished() {
  return (
    <Frame tab="home" sub="Finished at 17:03" progress={100}>
      <div className="grid h-full grid-cols-[1fr_232px] gap-3">
        <div className="card flex flex-col gap-3 p-4!">
          <div className="flex items-start gap-3">
            <div className="min-w-0 flex-1">
              <div className="truncate text-[20px] font-bold">headphone_stand</div>
              <div className="text-[14px] text-ink-2">PLA from Box 1 · 1B</div>
            </div>
            <span className="pill tone-good text-[14px]!">Finished</span>
          </div>
          <div className="flex gap-4">
            <ThumbFill src={STAND} frac={1} size={150} top={0.19} bottom={0.93} />
            <div className="grid flex-1 grid-cols-1 content-center gap-3">
              <Stat k="Printing" v="4 h 46 m" sub="Slicer said 4 h 51 m" />
              <Stat k="Filament" v="41.2 m" sub="122 g" />
            </div>
          </div>
          <div className="mt-auto grid grid-cols-2 gap-3">
            <button className="btn btn-primary h-[56px] text-[16px]!"><RotateCcw size={20} /> Print again</button>
            <button className="btn h-[56px] text-[16px]!"><Check size={20} /> Done</button>
          </div>
        </div>
        <div className="flex h-full w-[232px] flex-col gap-3">
          <IdleRow h={NOZZLE} now={118} line="Cooling" vals={hold(250, 0.8, 380).concat(cool(250, 100, 140, 220))} />
          <IdleRow h={BED} now={52} line="Cooling" vals={hold(60, 0.3).slice(0, 450).concat(cool(60, 30, 300).slice(0, 150))} />
          <IdleRow h={CHAMBER} now={37} line="Steady" vals={rise(35, 37)} />
        </div>
      </div>
    </Frame>
  )
}

function IdleRow({ h, now, line, vals }: { h: typeof NOZZLE; now: number; line: string; vals: number[] }) {
  return (
    <div className="card flex flex-1 flex-col justify-between p-3!">
      <div className="flex items-center gap-2 text-[14px] font-semibold text-ink-2"><Swatch c={h.c} />{h.name}<span className="ml-auto text-[13px] text-ink-3">Off</span></div>
      <div className="flex items-baseline gap-2"><span className="num text-[28px] leading-none font-bold">{now}°</span><span className="text-[13px] text-ink-3">{line}</span></div>
      <Spark vals={vals} w={206} h={30} color={h.c} />
    </div>
  )
}

// ---- Objects: leave one out of the print ---------------------------------------------------------------------------------------

const OBJECTS = [
  { name: 'stand', state: 'now', pts: [[150, 150], [240, 150], [240, 240], [150, 240]] },
  { name: 'clip_1', state: 'wait', pts: [[80, 260], [130, 260], [130, 310], [80, 310]] },
  { name: 'clip_2', state: 'wait', pts: [[260, 260], [310, 260], [310, 310], [260, 310]] },
  { name: 'clip_3', state: 'gone', pts: [[260, 80], [310, 80], [310, 130], [260, 130]] },
]

function ObjectsMap({ size, picked }: { size: number; picked?: string }) {
  const bed = 390
  const s = (v: number) => (v / bed) * (size - 20) + 10
  return (
    <svg width={size} height={size} className="block rounded-xl bg-inset">
      {[1, 2, 3].map((i) => (
        <g key={i} stroke="var(--line)">
          <line x1={(size * i) / 4} x2={(size * i) / 4} y1={8} y2={size - 8} />
          <line y1={(size * i) / 4} y2={(size * i) / 4} x1={8} x2={size - 8} />
        </g>
      ))}
      {OBJECTS.map((o) => {
        const c = o.state === 'now' ? 'var(--accent)' : o.state === 'gone' ? 'var(--red)' : 'var(--green)'
        const pts = o.pts.map(([x, y]) => [s(x), s(bed - y)])
        const cx = pts.reduce((a, p) => a + p[0], 0) / pts.length
        const cy = pts.reduce((a, p) => a + p[1], 0) / pts.length
        return (
          <g key={o.name}>
            <polygon points={pts.map((p) => p.join(',')).join(' ')} fill={c} fillOpacity={o.state === 'gone' ? 0.08 : 0.22} stroke={c} strokeWidth={o.name === picked ? 3.5 : 2} strokeDasharray={o.state === 'gone' ? '4 4' : undefined} />
            <text x={cx} y={cy + 5} textAnchor="middle" fontSize={13} fontWeight={700} fill="var(--ink)">{o.name}</text>
          </g>
        )
      })}
      {/* The toolhead, from toolhead.position: a ring with crosshairs so it reads at a glance over any object. */}
      <g stroke="var(--ink)" strokeOpacity={0.35} strokeWidth={1}>
        <line x1={s(214)} x2={s(214)} y1={8} y2={size - 8} />
        <line y1={s(bed - 178)} y2={s(bed - 178)} x1={8} x2={size - 8} />
      </g>
      <circle cx={s(214)} cy={s(bed - 178)} r={9} fill="none" stroke="var(--ink)" strokeWidth={2.5} />
      <circle cx={s(214)} cy={s(bed - 178)} r={3.5} fill="var(--ink)" />
    </svg>
  )
}

export function Objects({ ask }: { ask?: boolean }) {
  return (
    <Frame tab="home" title={<Back>Objects · headphone_stand</Back>} progress={47}>
      <div className="grid h-full grid-cols-[auto_1fr] gap-3">
        <div className="card p-2.5!"><ObjectsMap size={376} picked={ask ? 'clip_2' : undefined} /></div>
        <div className="card flex flex-col p-0!">
          {OBJECTS.map((o, i) => (
            <div key={o.name} className={`flex h-[70px] items-center gap-2.5 px-3 ${i ? 'border-t border-line' : ''}`}>
              <i className="inline-block h-[14px] w-[14px] flex-none rounded" style={{ background: o.state === 'now' ? 'var(--accent)' : o.state === 'gone' ? 'var(--red)' : 'var(--green)' }} />
              <span className="flex min-w-0 flex-1 flex-col leading-tight">
                <span className={`truncate text-[16px] font-bold ${o.state === 'gone' ? 'text-ink-3 line-through' : ''}`}>{o.name}</span>
                <span className="text-[13px] text-ink-3">{o.state === 'now' ? 'Printing now' : o.state === 'gone' ? 'Left out' : 'Printing'}</span>
              </span>
              {o.state !== 'gone' && <button className="btn btn-danger h-[50px] px-3! text-[15px]!">Leave out</button>}
            </div>
          ))}
        </div>
      </div>
      {ask && (
        <Dim>
          <div className="card flex w-[440px] flex-col gap-3 p-5!">
            <div className="text-[20px] font-bold">Leave clip_2 out of the print?</div>
            <div className="mt-2 grid grid-cols-2 gap-3">
              <button className="btn h-[56px] text-[16px]!">Keep it</button>
              <button className="btn btn-danger h-[56px] text-[16px]!"><X size={20} /> Leave out</button>
            </div>
          </div>
        </Dim>
      )}
    </Frame>
  )
}

// ---- Overlays over Printing -------------------------------------------------------------------------------------------------------

function Dim({ children }: { children: ReactNode }) {
  return <div className="absolute inset-0 grid place-items-center bg-[rgb(0_0_0/0.6)]">{children}</div>
}

export function CancelAsk() {
  return (
    <Dim>
      <div className="card flex w-[440px] flex-col gap-3 p-5!">
        <div className="text-[20px] font-bold">Cancel this print?</div>
        <div className="mt-2 grid grid-cols-2 gap-3">
          <button className="btn h-[56px] text-[16px]!">Keep printing</button>
          <button className="btn btn-danger h-[56px] text-[16px]!"><X size={20} /> Cancel print</button>
        </div>
      </div>
    </Dim>
  )
}

export function TempsChart() {
  const w = 600
  const h = 190
  const y = (v: number) => 6 + (h - 12) * (1 - v / 270)
  const lines = [
    { c: NOZZLE.c, vals: hold(250, 0.8), target: 250 },
    { c: BED.c, vals: hold(60, 0.3), target: 60 },
    { c: CHAMBER.c, vals: rise(34, 38) },
  ]
  return (
    <Dim>
      <div className="card flex w-[660px] flex-col gap-2 p-4!">
        <div className="flex items-center">
          <span className="text-[18px] font-bold">Temperatures</span>
          <span className="ml-3 text-[13px] text-ink-3">Last 10 minutes</span>
          <button className="btn ml-auto h-[44px] w-[44px] p-0!"><X size={20} /></button>
        </div>
        <svg width={w} height={h} className="mx-auto block">
          {[50, 100, 150, 200, 250].map((g) => (
            <g key={g}>
              <line x1={30} x2={w} y1={y(g)} y2={y(g)} stroke="var(--line)" />
              <text x={0} y={y(g) + 4} fill="var(--ink-3)" fontSize={12}>{g}</text>
            </g>
          ))}
          {lines.map((l, i) => (
            <g key={i} transform="translate(30 0)">
              {l.target && <line x1={0} x2={w - 30} y1={y(l.target)} y2={y(l.target)} stroke={l.c} strokeOpacity={0.45} strokeDasharray="3 4" />}
              <polyline fill="none" stroke={l.c} strokeWidth={2} points={l.vals.filter((_, j) => j % 2 === 0).map((v, j, a) => `${(j / (a.length - 1)) * (w - 30)},${y(v)}`).join(' ')} />
            </g>
          ))}
        </svg>
        <div className="grid grid-cols-3 gap-2">
          {[
            [NOZZLE, '250°', '250°'],
            [BED, '60°', '60°'],
            [CHAMBER, '38°', 'Off'],
          ].map(([hh, now, tg]) => {
            const he = hh as typeof NOZZLE
            return (
              <div key={he.name} className="flex items-center gap-1.5 rounded-xl bg-inset p-1.5">
                <Swatch c={he.c} />
                <span className="flex flex-col leading-tight"><span className="text-[13px] font-semibold text-ink-2">{he.name}</span><span className="num text-[16px] font-bold">{now as string}</span></span>
                <button className="btn ml-auto h-[44px] w-[40px] p-0! text-[20px]!">−</button>
                <span className="num w-[42px] text-center text-[15px] font-bold">{tg as string}</span>
                <button className="btn h-[44px] w-[40px] p-0! text-[20px]!">+</button>
              </div>
            )
          })}
        </div>
      </div>
    </Dim>
  )
}

