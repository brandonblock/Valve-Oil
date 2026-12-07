// Single pieces of the VO screen in a few versions each, so the operator can choose one piece at a time.
//   #choice/<id> shows one choice's versions side by side, each at the panel's real pixel size.
import type { ReactNode } from 'react'
import {
  ArrowDown,
  ArrowDownToLine,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  ArrowUpToLine,
  Delete,
  Fan,
  Flame,
  House,
  Layers,
  Move,
  OctagonX,
  Power,
  RotateCcw,
  Thermometer,
  Folder,
  Box,
  SlidersHorizontal,
  Pause,
  X,
} from 'lucide-react'
import { HeaterTile, Spool } from './main'

export const STAND = '/dev/vo-screen/thumb-stand.svg'
export const PLANTER = '/dev/vo-screen/thumb-planter.svg'

// ---- made-up but plausible data -------------------------------------------------------------------------------------

const wobble = (i: number, a: number) => Math.sin(i * 0.37) * a * 0.6 + Math.sin(i * 1.73 + 1) * a * 0.4
export const hold = (t: number, a = 0.6, n = 600) => Array.from({ length: n }, (_, i) => t + wobble(i, a))
export const cool = (from: number, to: number, tau: number, n = 600) => Array.from({ length: n }, (_, i) => to + (from - to) * Math.exp(-i / tau) + wobble(i, 0.15))
export const rise = (from: number, to: number, n = 600) => Array.from({ length: n }, (_, i) => from + ((to - from) * i) / n + wobble(i, 0.2))

export const NOZZLE = { c: 'var(--series-1)', name: 'Nozzle', icon: <Flame size={16} /> }
export const BED = { c: 'var(--series-2)', name: 'Bed', icon: <Layers size={16} /> }
export const CHAMBER = { c: 'var(--series-3)', name: 'Chamber', icon: <Thermometer size={16} /> }

export function Spark({ vals, w, h, color, target, span = 10 }: { vals: number[]; w: number; h: number; color: string; target?: number; span?: number }) {
  let lo = Math.min(...vals, target ?? Infinity)
  let hi = Math.max(...vals, target ?? -Infinity)
  if (hi - lo < span) {
    const mid = (hi + lo) / 2
    lo = mid - span / 2
    hi = mid + span / 2
  }
  const y = (v: number) => 2 + (h - 4) * (1 - (v - lo) / (hi - lo))
  const step = Math.max(1, Math.floor(vals.length / w))
  const pts = vals.filter((_, i) => i % step === 0).map((v, i, a) => `${((i / (a.length - 1)) * w).toFixed(1)},${y(v).toFixed(1)}`)
  return (
    <svg width={w} height={h} className="block">
      {target ? <line x1={0} x2={w} y1={y(target)} y2={y(target)} stroke={color} strokeOpacity={0.45} strokeDasharray="3 4" /> : null}
      <polyline points={pts.join(' ')} fill="none" stroke={color} strokeWidth={2} strokeLinejoin="round" />
    </svg>
  )
}

export function Swatch({ c }: { c: string }) {
  return <i className="inline-block h-[18px] w-[4px] flex-none rounded-sm" style={{ background: c }} />
}

export function Bar({ pct, h = 8, className = '' }: { pct: number; h?: number; className?: string }) {
  return (
    <div className={`overflow-hidden rounded-full bg-inset ${className}`} style={{ height: h }}>
      <div className="h-full rounded-full bg-accent" style={{ width: `${pct}%` }} />
    </div>
  )
}

export function Stat({ k, v, sub }: { k: string; v: ReactNode; sub?: ReactNode }) {
  return (
    <div className="min-w-0">
      <div className="section-label">{k}</div>
      <div className="num truncate text-[18px] leading-tight font-bold">{v}</div>
      {sub && <div className="truncate text-[13px] text-ink-2">{sub}</div>}
    </div>
  )
}

export function TimeRow() {
  return (
    <div className="grid grid-cols-3 gap-2">
      <Stat k="Elapsed" v="2 h 15 m" />
      <Stat k="Left" v="2 h 31 m" />
      <Stat k="Done at" v="17:03" />
    </div>
  )
}

export function PrintTitle() {
  return (
    <div className="flex items-start gap-3">
      <div className="min-w-0 flex-1">
        <div className="truncate text-[20px] font-bold">headphone_stand</div>
        <div className="text-[14px] text-ink-2">PLA from Box 1 · 1B</div>
      </div>
      <Spool color="#f2f2f2" size={40} />
    </div>
  )
}

// ---- Printing: the print card's top ----------------------------------------------------------------------------------

function HeroCard({ children }: { children: ReactNode }) {
  return <div className="card flex w-[448px] flex-col gap-3 p-4!">{children}</div>
}

function HeroToday() {
  return (
    <HeroCard>
      <PrintTitle />
      <div className="flex items-baseline gap-3">
        <span className="num text-[64px] leading-none font-bold">47</span>
        <span className="text-[24px] font-bold text-ink-3">%</span>
      </div>
      <Bar pct={47} h={12} />
      <TimeRow />
    </HeroCard>
  )
}

/** The slicer's picture of the part, filled in from the bottom as the print rises. bbox is where the part sits in it. */
export function ThumbFill({ src, frac, size, top, bottom }: { src: string; frac: number; size: number; top: number; bottom: number }) {
  const edge = bottom - frac * (bottom - top)
  return (
    <div className="relative flex-none overflow-hidden rounded-xl bg-inset" style={{ width: size, height: size }}>
      <img src={src} alt="" className="absolute inset-0 h-full w-full opacity-[0.16] grayscale" />
      <img src={src} alt="" className="absolute inset-0 h-full w-full" style={{ clipPath: `inset(${edge * 100}% 0 0 0)` }} />
      {frac < 1 && <div className="absolute right-2 left-2 h-[2px] rounded bg-accent" style={{ top: `${edge * 100}%` }} />}
    </div>
  )
}

function HeroNumbers() {
  return (
    <div className="flex min-w-0 flex-1 flex-col justify-center gap-2">
      <div className="flex items-baseline gap-1.5">
        <span className="num text-[56px] leading-none font-bold">47</span>
        <span className="text-[22px] font-bold text-ink-3">%</span>
      </div>
      <Bar pct={47} h={10} />
      <div className="num text-[16px] font-semibold">Layer 128 <span className="text-ink-3">/ 272</span></div>
      <div className="num text-[16px] font-semibold">Z 25.6 <span className="text-ink-3">/ 54.4 mm</span></div>
    </div>
  )
}

function HeroThumb() {
  return (
    <HeroCard>
      <PrintTitle />
      <div className="flex gap-4">
        <ThumbFill src={STAND} frac={128 / 272} size={176} top={0.19} bottom={0.93} />
        <HeroNumbers />
      </div>
      <TimeRow />
    </HeroCard>
  )
}

function Tower() {
  const bands = 34
  const done = Math.round((bands * 128) / 272)
  return (
    <div className="relative flex h-[176px] w-[176px] flex-none items-end justify-center rounded-xl bg-inset pb-3">
      <span className="num absolute top-2 left-2.5 text-[13px] text-ink-3">54.4</span>
      <span className="num absolute bottom-2 left-2.5 text-[13px] text-ink-3">0</span>
      <div className="ml-10 flex w-[96px] flex-col-reverse gap-[1px]">
        {Array.from({ length: bands }, (_, i) => (
          <div key={i} className={`h-[3.6px] rounded-[1px] ${i < done - 1 ? 'bg-accent opacity-80' : i === done - 1 ? 'bg-ink' : 'bg-line-strong opacity-50'}`} />
        ))}
      </div>
    </div>
  )
}

function HeroTower() {
  return (
    <HeroCard>
      <PrintTitle />
      <div className="flex gap-4">
        <Tower />
        <HeroNumbers />
      </div>
      <TimeRow />
    </HeroCard>
  )
}

/** The build plate from above: each object's outline from Klipper's exclude_object, the toolhead as a dot. */
function PlateMap({ size }: { size: number }) {
  const bed = 390
  const s = (v: number) => (v / bed) * (size - 16) + 8
  const objs = [
    { name: 'stand', pts: [[150, 150], [240, 150], [240, 240], [150, 240]], state: 'now' },
    { name: 'clip_1', pts: [[90, 260], [130, 260], [130, 300], [90, 300]], state: 'wait' },
    { name: 'clip_2', pts: [[260, 260], [300, 260], [300, 300], [260, 300]], state: 'gone' },
  ]
  const head = [212, 176]
  return (
    <svg width={size} height={size} className="block flex-none rounded-xl bg-inset">
      {[1, 2, 3].map((i) => (
        <g key={i} stroke="var(--line)" strokeWidth={1}>
          <line x1={(size * i) / 4} x2={(size * i) / 4} y1={6} y2={size - 6} />
          <line y1={(size * i) / 4} y2={(size * i) / 4} x1={6} x2={size - 6} />
        </g>
      ))}
      {objs.map((o) => (
        <g key={o.name}>
          <polygon
            points={o.pts.map(([x, y]) => `${s(x)},${s(bed - y)}`).join(' ')}
            fill={o.state === 'now' ? 'var(--accent-tint)' : 'none'}
            stroke={o.state === 'now' ? 'var(--accent)' : 'var(--ink-3)'}
            strokeWidth={o.state === 'now' ? 2 : 1.5}
            strokeDasharray={o.state === 'gone' ? '3 3' : undefined}
          />
          {o.state === 'gone' && (
            <path d={`M${s(o.pts[0][0])},${s(bed - o.pts[0][1])} L${s(o.pts[2][0])},${s(bed - o.pts[2][1])}`} stroke="var(--ink-3)" strokeWidth={1.5} />
          )}
        </g>
      ))}
      <circle cx={s(head[0])} cy={s(bed - head[1])} r={6} fill="var(--accent)" stroke="var(--page)" strokeWidth={2} />
    </svg>
  )
}

function HeroMap() {
  return (
    <HeroCard>
      <PrintTitle />
      <div className="flex gap-4">
        <PlateMap size={176} />
        <div className="flex min-w-0 flex-1 flex-col justify-center gap-2">
          <div className="flex items-baseline gap-1.5">
            <span className="num text-[56px] leading-none font-bold">47</span>
            <span className="text-[22px] font-bold text-ink-3">%</span>
          </div>
          <Bar pct={47} h={10} />
          <div className="num text-[16px] font-semibold">Layer 128 <span className="text-ink-3">/ 272</span></div>
          <div className="truncate text-[15px] font-semibold"><span className="text-accent-ink">stand</span> <span className="text-ink-3">· 1 of 3 left out</span></div>
        </div>
      </div>
      <TimeRow />
    </HeroCard>
  )
}

/** The print card as chosen: the slicer's picture filling up, the numbers beside it, the live tiles, the buttons. */
export function PrintCard() {
  return (
    <div className="card flex h-full flex-col gap-3 p-4!">
      <PrintTitle />
      <div className="flex gap-4">
        <ThumbFill src={STAND} frac={128 / 272} size={150} top={0.19} bottom={0.93} />
        <div className="flex min-w-0 flex-1 flex-col justify-center gap-2">
          <div className="flex items-baseline gap-1.5">
            <span className="num text-[52px] leading-none font-bold">47</span>
            <span className="text-[20px] font-bold text-ink-3">%</span>
          </div>
          <Bar pct={47} h={10} />
          <div className="num text-[16px] font-semibold">Layer 128 <span className="text-ink-3">/ 272</span></div>
          <div className="num text-[16px] font-semibold">2 h 31 m <span className="text-ink-3">left</span></div>
        </div>
      </div>
      <LiveTiles />
      <div className="mt-auto grid grid-cols-3 gap-3">
        <button className="btn h-[52px] text-[16px]!"><Pause size={20} /> Pause</button>
        <button className="btn h-[52px] text-[16px]!"><SlidersHorizontal size={20} /> Tune</button>
        <button className="btn btn-danger h-[52px] text-[16px]!"><X size={20} /> Cancel</button>
      </div>
    </div>
  )
}

// ---- Printing: a live strip in the print card ------------------------------------------------------------------------

function LiveTile({ k, v, unit, sub }: { k: string; v: string; unit: string; sub: string }) {
  return (
    <div className="min-w-0 rounded-xl bg-inset px-2.5 py-2">
      <div className="section-label">{k}</div>
      <div className="num truncate text-[20px] leading-tight font-bold">
        {v}
        <span className="text-[13px] text-ink-3"> {unit}</span>
      </div>
      <div className="truncate text-[13px] text-ink-2">{sub}</div>
    </div>
  )
}

export function LiveTiles() {
  return (
    <div className="grid w-full min-w-[416px] grid-cols-4 gap-2">
      <LiveTile k="Speed" v="182" unit="" sub="mm/s" />
      <LiveTile k="Flow" v="14.2" unit="" sub="mm³/s" />
      <LiveTile k="Filament" v="18.2" unit="m" sub="of 41 m" />
      <LiveTile k="Part fan" v="80" unit="%" sub="Aux 40%" />
    </div>
  )
}

function LiveLine() {
  return (
    <div className="flex w-[416px] items-center justify-between rounded-xl bg-inset px-3 py-2.5 text-[15px] font-semibold">
      <span className="num">182 <span className="text-ink-3">mm/s</span></span>
      <span className="num">14.2 <span className="text-ink-3">mm³/s</span></span>
      <span className="num">18.2 <span className="text-ink-3">/ 41 m</span></span>
      <span className="num"><Fan size={15} className="inline text-ink-3" /> 80%</span>
    </div>
  )
}

// ---- Printing: the right column ---------------------------------------------------------------------------------------

function Column({ children }: { children: ReactNode }) {
  return <div className="flex h-[400px] w-[232px] flex-col gap-3">{children}</div>
}

function ColToday() {
  return (
    <div className="grid h-[400px] w-[232px] grid-rows-3 gap-3">
      <HeaterTile icon={<Flame size={18} />} name="Nozzle" now={250} target={250} heating />
      <HeaterTile icon={<Layers size={18} />} name="Bed" now={60} target={60} heating />
      <HeaterTile icon={<Thermometer size={18} />} name="Chamber" now={38} target={0} />
    </div>
  )
}

export function SparkRow({ h, now, target, power, trend, vals }: { h: typeof NOZZLE; now: number; target?: number; power?: number; trend: string; vals: number[] }) {
  return (
    <div className="card flex flex-1 flex-col justify-between p-3!">
      <div className="flex items-center gap-2 text-[14px] font-semibold text-ink-2">
        <Swatch c={h.c} />
        {h.name}
        {power != null && (
          <span className="num ml-auto flex items-center gap-1.5 text-[13px]">
            {power}%
            <span className="inline-block h-[4px] w-[30px] overflow-hidden rounded bg-inset"><span className="block h-full bg-accent" style={{ width: `${power}%` }} /></span>
          </span>
        )}
      </div>
      <div className="flex items-baseline gap-2">
        <span className="num text-[28px] leading-none font-bold">{now}°</span>
        <span className="text-[14px] font-semibold text-ink-2">{target ? `→ ${target}` : 'Off'}</span>
        <span className="ml-auto text-[13px] text-ink-3">{trend}</span>
      </div>
      <Spark vals={vals} w={206} h={30} color={h.c} target={target} />
    </div>
  )
}

export function ColSpark({ starting }: { starting?: boolean } = {}) {
  return (
    <Column>
      {starting ? (
        <SparkRow h={NOZZLE} now={150} target={150} power={18} trend="Holding" vals={rise(30, 150, 300).concat(hold(150, 0.6, 300))} />
      ) : (
        <SparkRow h={NOZZLE} now={250} target={250} power={46} trend="Holding" vals={hold(250, 0.8)} />
      )}
      <SparkRow h={BED} now={60} target={60} power={22} trend="Holding" vals={hold(60, 0.3)} />
      <SparkRow h={CHAMBER} now={38} trend="+0.4°/min" vals={rise(34, 38)} />
    </Column>
  )
}

function ColGraph() {
  const w = 206
  const h = 214
  const lines = [
    { c: NOZZLE.c, vals: hold(250, 0.8), target: 250 },
    { c: BED.c, vals: hold(60, 0.3), target: 60 },
    { c: CHAMBER.c, vals: rise(34, 38) },
  ]
  const y = (v: number) => 6 + (h - 12) * (1 - v / 270)
  return (
    <Column>
      <div className="card flex flex-col gap-1 p-3!">
        <div className="flex justify-between text-[13px] text-ink-3"><span className="section-label">Temperatures</span><span>10 min</span></div>
        <svg width={w} height={h} className="block">
          {[50, 100, 150, 200, 250].map((g) => <line key={g} x1={0} x2={w} y1={y(g)} y2={y(g)} stroke="var(--line)" />)}
          {lines.map((l, i) => (
            <g key={i}>
              {l.target && <line x1={0} x2={w} y1={y(l.target)} y2={y(l.target)} stroke={l.c} strokeOpacity={0.45} strokeDasharray="3 4" />}
              <polyline fill="none" stroke={l.c} strokeWidth={2} points={l.vals.filter((_, j) => j % 3 === 0).map((v, j, a) => `${(j / (a.length - 1)) * w},${y(v)}`).join(' ')} />
            </g>
          ))}
        </svg>
      </div>
      <div className="card flex flex-1 flex-col justify-around px-3! py-1!">
        {[
          [NOZZLE, '250', '250'],
          [BED, '60', '60'],
          [CHAMBER, '38', ''],
        ].map(([hh, now, tg]) => {
          const he = hh as typeof NOZZLE
          return (
            <div key={he.name} className="flex items-center gap-2 text-[15px]">
              <Swatch c={he.c} />
              <span className="font-semibold">{he.name}</span>
              <span className="num ml-auto font-bold">{now as string}°</span>
              <span className="num w-[44px] text-right text-[14px] text-ink-3">{tg ? `→${tg as string}` : 'Off'}</span>
            </div>
          )
        })}
      </div>
    </Column>
  )
}

export function ColMotion() {
  const heater = (he: typeof NOZZLE, now: number, target: number) => (
    <div className="flex flex-col gap-1">
      <div className="flex items-center gap-2 text-[15px]">
        <Swatch c={he.c} />
        <span className="font-semibold">{he.name}</span>
        <span className="num ml-auto font-bold">{now}°</span>
        <span className="num w-[44px] text-right text-[14px] text-ink-3">{target ? `→${target}` : 'Off'}</span>
      </div>
    </div>
  )
  const fan = (name: string, pct: number) => (
    <div className="flex items-center gap-2 text-[14px]">
      <span className="w-[62px] font-semibold text-ink-2">{name}</span>
      <Bar pct={pct} h={6} className="flex-1" />
      <span className="num w-[38px] text-right font-bold">{pct}%</span>
    </div>
  )
  return (
    <Column>
      <div className="card flex flex-col gap-3 p-3!">
        {heater(NOZZLE, 250, 250)}
        {heater(BED, 60, 60)}
        {heater(CHAMBER, 38, 0)}
      </div>
      <div className="card flex flex-1 flex-col justify-between p-3!">
        <div className="grid grid-cols-2 gap-x-2 gap-y-3">
          <Stat k="Speed" v="100%" sub="182 mm/s" />
          <Stat k="Flow" v="100%" sub="14.2 mm³/s" />
          <Stat k="Layer" v="128" sub="of 272" />
          <Stat k="Filament" v="18.2 m" sub="of 41 m" />
        </div>
        <div className="flex flex-col gap-2.5">
          {fan('Part', 80)}
          {fan('Aux', 40)}
          {fan('Exhaust', 0)}
        </div>
      </div>
    </Column>
  )
}

// ---- Home pieces -------------------------------------------------------------------------------------------------------

function HomeHeatersToday() {
  return (
    <div className="grid w-[692px] grid-cols-3 gap-3">
      <HeaterTile icon={<Flame size={18} />} name="Nozzle" now={28} target={0} />
      <HeaterTile icon={<Layers size={18} />} name="Bed" now={28} target={0} />
      <HeaterTile icon={<Thermometer size={18} />} name="Chamber" now={26} target={0} />
    </div>
  )
}

function IdleTile({ h, now, line, vals }: { h: typeof NOZZLE; now: number; line: string; vals: number[] }) {
  return (
    <div className="card flex flex-col gap-1.5 p-3!">
      <div className="flex items-center gap-2 text-[14px] font-semibold text-ink-2">
        <Swatch c={h.c} />
        {h.name}
        <span className="ml-auto text-[13px] text-ink-3">Off</span>
      </div>
      <div className="flex items-baseline gap-2">
        <span className="num text-[30px] leading-none font-bold">{now}°</span>
        <span className="text-[13px] text-ink-2">{line}</span>
      </div>
      <Spark vals={vals} w={196} h={28} color={h.c} />
    </div>
  )
}

export function HomeHeatersSpark() {
  return (
    <div className="grid w-[692px] grid-cols-3 gap-3">
      <IdleTile h={NOZZLE} now={41} line="Cooling −4°/min" vals={cool(130, 30, 160)} />
      <IdleTile h={BED} now={33} line="Cooling −1°/min" vals={cool(58, 27, 300)} />
      <IdleTile h={CHAMBER} now={26} line="Steady" vals={hold(26, 0.15)} />
    </div>
  )
}

function ReadyToday() {
  return (
    <div className="card flex h-[214px] w-[457px] flex-col p-4!">
      <div className="section-label">Ready to print</div>
      <div className="mt-1 truncate text-[20px] font-bold">planter_ribbed</div>
      <div className="text-[14px] text-ink-2">Last print, finished 2 days ago · 4 h 12 m · PLA</div>
      <div className="mt-auto flex gap-3">
        <button className="btn btn-primary h-[52px] flex-1 text-[16px]!"><RotateCcw size={18} /> Print again</button>
        <button className="btn h-[52px] flex-1 text-[16px]!"><Folder size={18} /> Files</button>
      </div>
    </div>
  )
}

export function ReadyThumb() {
  return (
    <div className="card flex h-[214px] w-[457px] gap-4 p-4!">
      <div className="h-[182px] w-[150px] flex-none overflow-hidden rounded-xl bg-inset">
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

function LoadedToday() {
  return (
    <div className="card flex h-[214px] w-[223px] flex-col gap-2 p-4!">
      <div className="section-label">Loaded</div>
      <div className="flex items-center gap-3">
        <Spool color="#f2f2f2" size={48} />
        <div className="min-w-0">
          <div className="line-clamp-2 text-[16px] leading-tight font-bold">QIDI PLA Matte</div>
          <div className="text-[13px] text-ink-2">Box 1 · 1B · T1</div>
        </div>
      </div>
      <button className="btn mt-auto h-[44px] text-[15px]!">Unload</button>
    </div>
  )
}

export function LoadedGauge() {
  return (
    <div className="card flex h-[214px] w-[223px] flex-col gap-2 p-4!">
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
      <button className="btn mt-auto h-[44px] text-[15px]!">Unload</button>
    </div>
  )
}

export const SLOTS = [
  { label: '1A', type: 'PLA', color: '#2b2f36' },
  { label: '1B', type: 'PLA', color: '#f2f2f2', loaded: true },
  { label: '1C', type: 'PETG', color: '#f2803a' },
  { label: '1D', type: '', color: '' },
]

function BoxStrip({ right }: { right: ReactNode }) {
  return (
    <div className="card flex w-[692px] items-center gap-4 px-4! py-2.5!">
      <span className="section-label whitespace-nowrap">Box 1</span>
      {SLOTS.map((s) => (
        <span key={s.label} className={`flex items-center gap-2 rounded-xl px-2 py-1 ${s.loaded ? 'bg-accent-tint shadow-[inset_0_0_0_1.5px_var(--accent)]' : ''}`}>
          <Spool color={s.color} size={30} empty={!s.type} />
          <span className="text-[14px] font-semibold">{s.type || 'Empty'}</span>
        </span>
      ))}
      <span className="ml-auto text-right whitespace-nowrap">{right}</span>
    </div>
  )
}

const BoxToday = () => <BoxStrip right={<span className="text-[14px] text-ink-2">26 °C · 14%</span>} />
export const BoxClimate = () => (
  <BoxStrip
    right={
      <span className="flex flex-col leading-tight">
        <span className="num text-[14px] font-semibold"><span className="text-accent-ink">Drying 55°</span> · 1 h 50 m</span>
        <span className="num text-[13px] text-ink-2">Humidity 14% · 26 °C</span>
      </span>
    }
  />
)

// ---- Control → Move layouts (the whole content area, since the layout is the question) -------------------------------

function Area({ children }: { children: ReactNode }) {
  return <div className="h-[412px] w-[716px] p-3">{children}</div>
}

function J({ children, primary, className = '', on }: { children: ReactNode; primary?: boolean; className?: string; on?: boolean }) {
  return <button className={`btn ${primary ? 'btn-primary' : ''} ${on ? 'tool-on' : ''} flex-col gap-0.5! p-0! text-[14px]! ${className}`}>{children}</button>
}

function Pos({ a, v, className = '' }: { a: string; v: string; className?: string }) {
  return (
    <div className={`rounded-xl bg-inset px-3 py-2 ${className}`}>
      <div className="section-label">{a}</div>
      <div className="num text-[20px] font-bold">{v}</div>
    </div>
  )
}

const STEPS = ['0.1', '1', '10', '25']

function Pad({ cell }: { cell: number }) {
  const c = ''
  return (
    <div className="grid grid-cols-3 gap-2" style={{ gridTemplateColumns: `repeat(3, ${cell}px)`, gridAutoRows: `${cell}px` }}>
      <span />
      <J className={c}><ArrowUp size={26} />Y+</J>
      <span />
      <J className={c}><ArrowLeft size={26} />X−</J>
      <J primary className={c}><House size={24} />XY</J>
      <J className={c}><ArrowRight size={26} />X+</J>
      <span />
      <J className={c}><ArrowDown size={26} />Y−</J>
      <span />
    </div>
  )
}

function MoveMirror() {
  return (
    <Area>
      <div className="grid h-full grid-cols-[150px_1fr_150px] grid-rows-[1fr_auto] gap-3">
        <div className="card flex flex-col gap-2 p-2.5!">
          <Pos a="X" v="195.00" />
          <Pos a="Y" v="120.50" />
          <Pos a="Z" v="10.000" />
          <button className="btn mt-auto h-[52px] text-[15px]!"><Power size={18} /> Motors off</button>
        </div>
        <div className="card grid place-items-center p-2!">
          <Pad cell={84} />
        </div>
        <div className="card grid grid-rows-4 gap-2 p-2.5!">
          <J><ArrowUpToLine size={22} />Top</J>
          <J><ArrowUp size={24} />Bed up</J>
          <J><ArrowDown size={24} />Bed down</J>
          <J><ArrowDownToLine size={22} />Bottom</J>
        </div>
        <div className="card col-span-3 flex items-center gap-2 px-3! py-2.5!">
          <span className="section-label w-[44px]">Step</span>
          {STEPS.map((s) => <J key={s} on={s === '10'} className="h-[52px] w-[60px] text-[16px]!">{s}</J>)}
          <span className="section-label ml-auto w-[52px] text-right">Home</span>
          {['X', 'Y', 'Z'].map((a) => <J key={a} className="h-[52px] w-[56px] text-[16px]!">{a}</J>)}
          <J primary className="h-[52px] w-[84px] flex-row! gap-1.5! text-[16px]!"><House size={18} />All</J>
        </div>
      </div>
    </Area>
  )
}

function MoveFiveRows() {
  const row = 'h-[68px]'
  return (
    <Area>
      <div className="flex h-full gap-3">
        <div className="card flex flex-col gap-2 p-2.5!">
          <div className="grid grid-cols-2 gap-2">
            <Pos a="X" v="195.00" />
            <Pos a="Y" v="120.50" />
          </div>
          <Pad cell={76} />
          <button className="btn mt-auto h-[48px] text-[15px]!"><Power size={18} /> Motors off</button>
        </div>
        <div className="card flex w-[96px] flex-col gap-2 p-2!">
          <J className={row}><ArrowUpToLine size={20} />Top</J>
          <J className={row}><ArrowUp size={22} />Bed up</J>
          <J primary className={row}><House size={20} />Z</J>
          <J className={row}><ArrowDown size={22} />Bed down</J>
          <J className={row}><ArrowDownToLine size={20} />Bottom</J>
        </div>
        <div className="flex min-w-0 flex-1 flex-col gap-3">
          <Pos a="Z" v="10.000" className="card! bg-surface!" />
          <div className="card flex flex-col gap-2 p-3!">
            <div className="section-label">Step mm</div>
            <div className="grid grid-cols-2 gap-2">{STEPS.map((s) => <J key={s} on={s === '10'} className="h-[56px] text-[17px]!">{s}</J>)}</div>
          </div>
          <div className="card flex flex-1 flex-col gap-2 p-3!">
            <div className="section-label">Home</div>
            <div className="grid flex-1 grid-cols-3 gap-2">
              {['X', 'Y'].map((a) => <J key={a} className="text-[17px]!">{a}</J>)}
              <J primary className="flex-row! gap-1.5! text-[17px]!"><House size={18} />All</J>
            </div>
          </div>
        </div>
      </div>
    </Area>
  )
}

function MoveBand() {
  return (
    <Area>
      <div className="flex h-full flex-col gap-3">
        <div className="grid grid-cols-3 gap-3">
          <Pos a="X" v="195.00" className="card! bg-surface! py-1.5!" />
          <Pos a="Y" v="120.50" className="card! bg-surface! py-1.5!" />
          <Pos a="Z" v="10.000" className="card! bg-surface! py-1.5!" />
        </div>
        <div className="grid min-h-0 flex-1 grid-cols-[auto_104px_1fr] gap-3">
          <div className="card grid place-items-center p-2.5!"><Pad cell={78} /></div>
          <div className="card grid grid-rows-5 gap-1.5 p-2!">
            <J><ArrowUpToLine size={20} />Top</J>
            <J><ArrowUp size={22} />Bed up</J>
            <J primary><House size={20} />Z</J>
            <J><ArrowDown size={22} />Bed down</J>
            <J><ArrowDownToLine size={20} />Bottom</J>
          </div>
          <div className="card flex flex-col gap-2 p-3!">
            <div className="section-label">Step mm</div>
            <div className="grid grid-cols-4 gap-1.5">{STEPS.map((s) => <J key={s} on={s === '10'} className="h-[52px] text-[16px]!">{s}</J>)}</div>
            <div className="section-label mt-1">Home</div>
            <div className="grid grid-cols-3 gap-1.5">
              {['X', 'Y'].map((a) => <J key={a} className="h-[52px] text-[16px]!">{a}</J>)}
              <J primary className="h-[52px] flex-row! gap-1.5! text-[16px]!"><House size={17} />All</J>
            </div>
            <button className="btn mt-auto h-[52px] text-[15px]!"><Power size={18} /> Motors off</button>
          </div>
        </div>
      </div>
    </Area>
  )
}

export function MoveSides() {
  return (
    <Area>
      <div className="flex h-full flex-col gap-3">
        <div className="grid grid-cols-3 gap-3">
          <Pos a="X" v="195.00" className="card! bg-surface! py-1.5!" />
          <Pos a="Y" v="120.50" className="card! bg-surface! py-1.5!" />
          <Pos a="Z" v="10.000" className="card! bg-surface! py-1.5!" />
        </div>
        <div className="grid min-h-0 flex-1 grid-cols-[132px_1fr_132px] gap-3">
          <div className="card flex flex-col gap-1.5 p-2!">
            <div className="section-label text-center">Step mm</div>
            <div className="grid flex-1 grid-rows-4 gap-1.5">{STEPS.map((s) => <J key={s} on={s === '10'} className="text-[17px]!">{s}</J>)}</div>
          </div>
          <div className="card grid place-items-center p-2!"><Pad cell={68} /></div>
          <div className="card flex flex-col gap-1.5 p-2!">
            <div className="section-label text-center">Bed</div>
            <div className="grid flex-1 grid-rows-4 gap-1.5">
              <J className="flex-row! justify-start! gap-2! pl-[22px]!"><ArrowUpToLine size={20} />Top</J>
              <J className="flex-row! justify-start! gap-2! pl-[22px]!"><ArrowUp size={20} />Up</J>
              <J className="flex-row! justify-start! gap-2! pl-[22px]!"><ArrowDown size={20} />Down</J>
              <J className="flex-row! justify-start! gap-2! pl-[22px]!"><ArrowDownToLine size={20} />Bottom</J>
            </div>
          </div>
        </div>
        <div className="card flex items-center gap-2 px-3! py-2!">
          <span className="section-label w-[52px]">Home</span>
          {['X', 'Y', 'Z'].map((a) => <J key={a} className="h-[52px] w-[72px] text-[16px]!">{a}</J>)}
          <J primary className="h-[52px] w-[104px] flex-row! gap-1.5! text-[16px]!"><House size={18} />All</J>
          <button className="btn ml-auto h-[52px] px-5! text-[15px]!"><Power size={18} /> Motors off</button>
        </div>
      </div>
    </Area>
  )
}

// ---- Control → Temperatures: the target ---------------------------------------------------------------------------------

function TargetRow({ name, icon, now, target, pending, upOff, downOff, first }: { name: string; icon: ReactNode; now: number; target: string; pending?: boolean; upOff?: boolean; downOff?: boolean; first?: boolean }) {
  return (
    <div className={`flex h-[84px] w-[692px] items-center gap-4 px-4 ${first ? '' : 'border-t border-line'}`}>
      <span className="text-ink-2">{icon}</span>
      <span className="w-[100px] text-[17px] font-semibold">{name}</span>
      <span className="num w-[90px] text-[30px] font-bold">{now}°</span>
      <div className="ml-auto flex items-center gap-2">
        <button className={`btn h-[56px] w-[56px] p-0! text-[24px]! ${downOff ? 'opacity-40' : ''}`}>−</button>
        <div className={`num flex h-[56px] w-[104px] flex-col items-center justify-center rounded-xl bg-inset text-[26px] leading-none font-bold ${pending ? 'shadow-[inset_0_0_0_1.5px_var(--accent)]' : ''}`}>
          {target}
          {pending && <span className="mt-1 text-[11px] font-semibold tracking-wide text-accent-ink uppercase">Sending</span>}
        </div>
        <button className={`btn h-[56px] w-[56px] p-0! text-[24px]! ${upOff ? 'opacity-40' : ''}`}>+</button>
      </div>
    </div>
  )
}

export function TargetStepper() {
  return (
    <div className="card p-0!">
      <TargetRow first name="Nozzle" icon={<Flame size={20} />} now={212} target="255°" pending />
      <TargetRow name="Chamber" icon={<Thermometer size={20} />} now={61} target="68°" upOff />
      <TargetRow name="Bed" icon={<Layers size={20} />} now={27} target="Off" downOff />
    </div>
  )
}

export function Keypad() {
  const keys = ['1', '2', '3', '4', '5', '6', '7', '8', '9', 'Off', '0', '⌫']
  return (
    <div className="card flex w-[400px] flex-col gap-3 p-4!">
      <div className="flex items-baseline justify-between">
        <span className="text-[18px] font-bold">Chamber target</span>
        <span className="text-[14px] text-ink-3">30 to 68 °C</span>
      </div>
      <div className="num rounded-xl bg-inset px-4 py-2 text-right text-[34px] font-bold">
        6<span className="text-accent-ink">▏</span>
      </div>
      <div className="grid grid-cols-3 gap-2">
        {keys.map((k) => (
          <button key={k} className="btn h-[52px] text-[20px]!">{k === '⌫' ? <Delete size={22} /> : k}</button>
        ))}
      </div>
      <div className="grid grid-cols-2 gap-2">
        <button className="btn h-[52px] text-[16px]!">Cancel</button>
        <button className="btn btn-primary h-[52px] text-[16px]!">Set</button>
      </div>
    </div>
  )
}

// ---- the top bar ---------------------------------------------------------------------------------------------------------

function BarToday() {
  return (
    <header className="flex h-[56px] w-[716px] items-center gap-3 border-b border-line px-4">
      <div className="flex-1 truncate text-[19px] font-bold">QIDI Max 4</div>
      <span className="pill tone-accent h-[32px] text-[14px]!">Printing · 47%</span>
      <div className="num text-[15px] font-semibold text-ink-2">14:32</div>
      <button className="btn btn-danger h-[40px]! px-3! text-[15px]!"><OctagonX size={18} /> Stop</button>
    </header>
  )
}

function BarSlim() {
  return (
    <header className="flex h-[44px] w-[716px] items-center gap-3 border-b border-line px-3">
      <div className="flex-1 truncate text-[18px] font-bold">QIDI Max 4</div>
      <span className="pill tone-accent text-[14px]!">Printing</span>
      <div className="num text-[15px] font-semibold text-ink-2">14:32</div>
      <button className="estop h-[38px]! w-[52px] justify-center p-0!"><OctagonX size={20} /></button>
    </header>
  )
}

function BarProgress() {
  return (
    <header className="relative flex h-[56px] w-[716px] items-center gap-3 border-b border-line px-4">
      <div className="min-w-0 flex-1">
        <div className="truncate text-[17px] leading-tight font-bold">QIDI Max 4</div>
        <div className="truncate text-[13px] text-ink-2">headphone_stand · 47% · done at 17:03</div>
      </div>
      <div className="num text-[15px] font-semibold text-ink-2">14:32</div>
      <button className="estop h-[40px]! px-3! text-[15px]!"><OctagonX size={18} /> Stop</button>
      <div className="absolute right-0 -bottom-px left-0 h-[3px] bg-inset"><div className="h-full bg-accent" style={{ width: '47%' }} /></div>
    </header>
  )
}

function RailOnly() {
  const items = [
    { l: 'Home', i: <House size={24} />, on: true },
    { l: 'Files', i: <Folder size={24} /> },
    { l: 'Box', i: <Box size={24} /> },
    { l: 'Control', i: <Move size={24} /> },
    { l: 'Settings', i: <SlidersHorizontal size={24} /> },
  ]
  return (
    <nav className="flex h-[480px] w-[84px] flex-col items-stretch gap-1 border-r border-line bg-rail px-1.5 py-2">
      <div className="flex flex-col items-center gap-0.5 pb-1">
        <img src="/favicon.svg" alt="" width={16} height={30} />
        <span className="num text-[14px] font-semibold text-ink-2">14:32</span>
      </div>
      {items.map((t) => (
        <div key={t.l} className={`rail-item min-h-[60px]! ${t.on ? 'on' : ''}`} style={{ fontSize: 13 }}>
          {t.i}
          <span>{t.l}</span>
        </div>
      ))}
      <button className="estop mt-auto h-[56px] flex-col justify-center gap-0.5! p-0! text-[13px]!"><OctagonX size={22} />Stop</button>
    </nav>
  )
}

// ---- selected state -------------------------------------------------------------------------------------------------------

function TabsToday() {
  return (
    <div className="seg">
      <button className="on h-[38px]! px-4! text-[15px]!"><Move size={17} /> Move</button>
      <button className="h-[38px]! px-4! text-[15px]!"><Flame size={17} /> Temperatures</button>
      <button className="h-[38px]! px-4! text-[15px]!"><Fan size={17} /> Fans</button>
    </div>
  )
}

function TabsAccent() {
  return (
    <div className="seg">
      <button className="h-[38px]! bg-accent-tint! px-4! text-[15px]! text-accent-ink! shadow-[inset_0_0_0_1.5px_var(--accent)]!"><Move size={17} /> Move</button>
      <button className="h-[38px]! px-4! text-[15px]!"><Flame size={17} /> Temperatures</button>
      <button className="h-[38px]! px-4! text-[15px]!"><Fan size={17} /> Fans</button>
    </div>
  )
}

// ---- choices ------------------------------------------------------------------------------------------------------------

type Option = { key: string; label: string; el: () => ReactNode }
export const CHOICES: Record<string, { title: string; cols: number; options: Option[] }> = {
  'print-hero': {
    title: 'Printing: the top of the print card',
    cols: 2,
    options: [
      { key: 'Now', label: 'Today', el: HeroToday },
      { key: 'A', label: "The slicer's picture fills up as it prints", el: HeroThumb },
      { key: 'B', label: 'A stack of layers', el: HeroTower },
      { key: 'C', label: 'The plate from above, each object and the toolhead', el: HeroMap },
    ],
  },
  'print-live': {
    title: 'Printing: live numbers under the progress (new)',
    cols: 1,
    options: [
      { key: 'A', label: 'Four tiles', el: LiveTiles },
      { key: 'B', label: 'One line', el: LiveLine },
    ],
  },
  'print-side': {
    title: 'Printing: the right column',
    cols: 4,
    options: [
      { key: 'Now', label: 'Today', el: ColToday },
      { key: 'A', label: 'Heaters with their last 10 minutes', el: ColSpark },
      { key: 'B', label: 'One chart, then the numbers', el: ColGraph },
      { key: 'C', label: 'Small heaters, then speed, flow, fans', el: ColMotion },
    ],
  },
  'home-heaters': {
    title: 'Home: the heaters between prints',
    cols: 1,
    options: [
      { key: 'Now', label: 'Today', el: HomeHeatersToday },
      { key: 'A', label: 'With what each is doing and its last 10 minutes', el: HomeHeatersSpark },
    ],
  },
  'home-ready': {
    title: 'Home: the last print',
    cols: 2,
    options: [
      { key: 'Now', label: 'Today', el: ReadyToday },
      { key: 'A', label: "With the slicer's picture and how it ended", el: ReadyThumb },
    ],
  },
  'home-loaded': {
    title: 'Home: the loaded filament',
    cols: 2,
    options: [
      { key: 'Now', label: 'Today', el: LoadedToday },
      { key: 'A', label: "What's left on the spool (with Spoolman)", el: LoadedGauge },
    ],
  },
  'home-box': {
    title: 'Home: the Box strip',
    cols: 1,
    options: [
      { key: 'Now', label: 'Today', el: BoxToday },
      { key: 'A', label: 'Drying and humidity spelled out', el: BoxClimate },
    ],
  },
  move: {
    title: 'Control → Move: the layout',
    cols: 2,
    options: [
      { key: 'D', label: 'A and C together: positions on top, steps mirror the Z column', el: MoveSides },
      { key: 'A', label: 'Mirrored, step and home along the bottom', el: MoveMirror },
      { key: 'B', label: 'Z column with Home Z in the middle, as VO UI has it', el: MoveFiveRows },
      { key: 'C', label: 'Positions across the top, three equal cards', el: MoveBand },
    ],
  },
  'heat-target': {
    title: 'Control → Temperatures: setting a target',
    cols: 2,
    options: [
      { key: 'A', label: '− and +: just tapped, at the max, off', el: TargetStepper },
      { key: 'B', label: 'Tap the number for a keypad', el: Keypad },
    ],
  },
  'top-bar': {
    title: 'The top bar',
    cols: 1,
    options: [
      { key: 'Now', label: 'Today', el: BarToday },
      { key: 'A', label: 'Slimmer, Stop as an icon', el: BarSlim },
      { key: 'B', label: 'The print in the bar, with a progress line', el: BarProgress },
    ],
  },
  'no-bar': {
    title: 'Or no top bar: the clock and Stop move into the rail',
    cols: 1,
    options: [{ key: 'C', label: 'Rail', el: RailOnly }],
  },
  selected: {
    title: 'The chosen tab',
    cols: 2,
    options: [
      { key: 'Now', label: 'Today, grey', el: TabsToday },
      { key: 'A', label: 'Accent, like the chosen step', el: TabsAccent },
    ],
  },
}

export function ChoiceSheet({ id }: { id: string }) {
  const c = CHOICES[id]
  if (!c) return <div className="p-6 text-ink">no choice {id}</div>
  return (
    <div id="sheet" className="inline-flex flex-col gap-4 bg-[#000] p-5 text-ink" style={{ fontSize: 15 }}>
      <div className="text-[22px] font-bold">{c.title}</div>
      <div className="grid items-start gap-5" style={{ gridTemplateColumns: `repeat(${c.cols}, max-content)` }}>
        {c.options.map((o) => (
          <div key={o.key} className="flex flex-col gap-2">
            <div className="text-[17px] font-semibold">
              <span className={`mr-2 inline-grid h-[26px] min-w-[26px] place-items-center rounded-md px-1.5 text-[15px] ${o.key === 'Now' ? 'bg-inset text-ink-2' : 'bg-accent text-[#1b1407]'}`}>{o.key}</span>
              {o.label}
            </div>
            <div className="rounded-xl bg-page p-3">
              <o.el />
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

export const PARTS: Record<string, () => ReactNode> = {}
