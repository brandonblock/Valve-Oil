// Control → Move with VO UI's Extrude section as a fourth column, beside Bed: the nozzle's temperature, Retract, VO UI's
// lengths, Extrude, and the speed. It runs the extruder whatever feeds it, so it offers no tool.
import type { ReactNode } from 'react'
import { ArrowDown, ArrowDownToLine, ArrowLeft, ArrowRight, ArrowUp, ArrowUpToLine, Fan, Flame, House, Lock, Move, Power, Snowflake } from 'lucide-react'
import { Frame, Segments } from './main'

const chosen = 'bg-accent-tint! text-accent-ink! shadow-[inset_0_0_0_1.5px_var(--accent)]!'

function J({ children, primary, className = '', on }: { children: ReactNode; primary?: boolean; className?: string; on?: boolean }) {
  return <button className={`btn ${primary ? 'btn-primary' : ''} ${on ? 'tool-on' : ''} flex-col gap-0.5! p-0! text-[14px]! ${className}`}>{children}</button>
}

function ControlFrame({ children }: { children: ReactNode }) {
  const options = [
    { value: 'move', label: <><Move size={17} /> Move</> },
    { value: 'heat', label: <><Flame size={17} /> Temperatures</> },
    { value: 'fans', label: <><Fan size={17} /> Fans</> },
  ]
  return <Frame tab="control" title={<Segments value="move" options={options} />}>{children}</Frame>
}

function Pos({ a, v }: { a: string; v: string }) {
  return (
    <div className="card bg-surface! px-3! py-1.5!">
      <div className="section-label">{a}</div>
      <div className="num text-[20px] font-bold">{v}</div>
    </div>
  )
}

/** Move with VO UI's Extrude section as a fourth column: the nozzle's temperature, Retract, VO UI's lengths, Extrude,
 *  and the speed. Cold, the buttons stay and grey out under VO UI's "heat to" line, as VO UI does. */
function MoveExtrude({ cold, unhomed }: { cold?: boolean; unhomed?: boolean } = {}) {
  const cell = 68
  const side = 'flex-row! justify-start! gap-2! pl-[12px]!'
  const off = cold ? 'opacity-40' : ''
  return (
    <ControlFrame>
      {/* Move's area is 412 tall, as MoveSides' was, so its content ends 12 px above the other tabs'. */}
      <div className="-m-3 flex h-[412px] flex-col gap-3 p-3">
        <div className="grid grid-cols-3 gap-3">
          <Pos a="X" v="195.00" />
          <Pos a="Y" v="120.50" />
          <Pos a="Z" v="10.000" />
        </div>
        <div className="grid min-h-0 flex-1 grid-cols-[96px_1fr_112px_176px] gap-3">
          <div className="card flex flex-col gap-1.5 p-2!">
            <div className="section-label text-center">Step mm</div>
            <div className="grid flex-1 grid-rows-4 gap-1.5">{['0.1', '1', '10', '25'].map((s) => <J key={s} on={s === '10'} className="text-[17px]!">{s}</J>)}</div>
          </div>
          <div className="card grid place-items-center p-2!">
            <div className="grid gap-2" style={{ gridTemplateColumns: `repeat(3, ${cell}px)`, gridAutoRows: `${cell}px` }}>
              <span />
              <J><ArrowUp size={24} />Y+</J>
              <span />
              <J><ArrowLeft size={24} />X−</J>
              <J primary><House size={22} />XY</J>
              <J><ArrowRight size={24} />X+</J>
              <span />
              <J><ArrowDown size={24} />Y−</J>
              <span />
            </div>
          </div>
          <div className="card flex flex-col gap-1.5 p-2!">
            <div className="section-label text-center">Bed</div>
            <div className="grid flex-1 grid-rows-4 gap-1.5">
              <J className={side}><ArrowUpToLine size={20} />Top</J>
              <J className={side}><ArrowUp size={20} />Up</J>
              <J className={side}><ArrowDown size={20} />Down</J>
              <J className={side}><ArrowDownToLine size={20} />Bottom</J>
            </div>
          </div>
          <div className="card grid grid-rows-[auto_1fr_auto_1fr_auto] gap-1.5 p-2!">
            <div className="flex gap-1.5">
              <span className="section-label flex flex-1 items-center pl-1">Extruder</span>
              <div className={`num flex h-[40px] w-[76px] items-center justify-center gap-1 rounded-[10px] bg-inset text-[16px] font-bold ${cold ? 'text-[var(--blue)]' : ''}`}>
                {cold ? <Snowflake size={15} /> : <Flame size={15} className="text-accent-ink" />}{cold ? 41 : 221}°
              </div>
            </div>
            <J className={`flex-row! gap-2! text-[16px]! ${off}`}><ArrowUp size={20} />Retract</J>
            <div className="seg w-full">
              {['5', '10', '25', '50'].map((l) => (
                <button key={l} className={`h-[36px]! flex-1 justify-center px-0! text-[15px]! ${l === '10' ? chosen : ''}`}>{l}</button>
              ))}
            </div>
            <J primary={!cold} className={`flex-row! gap-2! text-[16px]! ${off}`}><ArrowDown size={20} />Extrude</J>
            {cold ? (
              <div className="flex h-[34px] items-center justify-center gap-1.5 text-[14px] font-semibold text-[var(--blue)]"><Snowflake size={14} /> Heat to 135 °C</div>
            ) : (
              <div className="flex h-[34px] items-center justify-end gap-1.5 text-[14px] text-ink-3">
                at
                <button className="num grid h-[34px] w-[52px] place-items-center rounded-[10px] bg-inset text-[16px] font-bold text-ink">5</button>
                mm/s
              </div>
            )}
          </div>
        </div>
        <div className="card flex items-center gap-2 px-3! py-2!">
          <span className="section-label w-[52px]">Home</span>
          {['X', 'Y', 'Z'].map((a) => <J key={a} className="h-[52px] w-[64px] text-[16px]!">{a}</J>)}
          <J primary className="h-[52px] w-[96px] flex-row! gap-1.5! text-[16px]!"><House size={18} />All</J>
          {/* VO UI's "Move without homing", beside Motors off while an axis isn't homed. */}
          {unhomed && <button className="btn btn-danger ml-auto h-[52px] px-4! text-[15px]!"><Lock size={18} /> No homing</button>}
          <button className={`btn ${unhomed ? '' : 'ml-auto'} h-[52px] px-4! text-[15px]!`}><Power size={18} /> Motors off</button>
        </div>
      </div>
    </ControlFrame>
  )
}

export const EXTRUDE: Record<string, () => ReactNode> = {
  'control-move-extrude': () => <MoveExtrude />,
  'control-move-extrude-cold': () => <MoveExtrude cold />,
  'control-move-extrude-unhomed': () => <MoveExtrude unhomed />,
}
