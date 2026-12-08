// The printer's time zone: the VO screen's Time zone row on Settings → About and its page of regions and places, and
// Valve Oil UI's Settings → General row with the Updates screen's line about it.
import { ChevronRight, Check, Clock, Globe, Info, Monitor, RefreshCw, SlidersHorizontal, Wifi } from 'lucide-react'
import type { ReactNode } from 'react'
import { Frame, Segments } from './main'
import { Row, SettingsCard } from '../../src/components/settings/common'

const ZONE = 'America/Chicago'
const NOW = '14:32'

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

const chosen = 'bg-accent-tint! text-accent-ink! shadow-[inset_0_0_0_1.5px_var(--accent)]!'

// ---- the VO screen ----------------------------------------------------------------------------------------------------

const PANES = [
  { value: 'screen', label: <><Monitor size={17} />Screen</> },
  { value: 'updates', label: <><RefreshCw size={17} />Updates</> },
  { value: 'network', label: <><Wifi size={17} />Network</> },
  { value: 'about', label: <><Info size={17} />About</> },
]

const VERSIONS = [
  ['Valve Oil', '26.12.06.1'],
  ['QIDI firmware', '01.01.07.02'],
  ['Klipper', 'v0.13.0-412-gd3c1f0a5'],
  ['Moonraker', 'v0.9.3-35-g8f1b2c4'],
  ['Host name', 'max4'],
]

/** Settings → About with the Time zone row first: the zone and the printer's time, opening the page. */
export function SettingsAboutTimeZone() {
  return (
    <Frame tab="settings" title={<Segments value="about" options={PANES} />}>
      <div className="flex h-full flex-col gap-3">
        <div className="card p-0!">
          <div className="flex h-[64px] items-center gap-3 px-4">
            <div className="min-w-0 flex-1 text-[16px] font-semibold">Time zone</div>
            <button className="btn h-[48px] gap-3! px-4! text-[16px]!">
              {ZONE} <span className="num text-ink-3">{NOW}</span> <ChevronRight size={18} className="text-ink-3" />
            </button>
          </div>
        </div>
        <div className="card p-0!">
          {VERSIONS.map(([k, v], i) => (
            <div key={k} className={`flex h-[52px] items-center px-4 ${i ? 'border-t border-line' : ''}`}>
              <span className="flex-1 text-[15px] text-ink-2">{k}</span>
              <span className="num text-[15px] font-semibold">{v}</span>
            </div>
          ))}
        </div>
      </div>
    </Frame>
  )
}

const REGIONS = ['Africa', 'America', 'Antarctica', 'Asia', 'Atlantic', 'Australia', 'Europe', 'Indian', 'Pacific', 'UTC']

// A slice of America's places, as the list shows them scrolled to the chosen one.
const PLACES: [string, string][] = [
  ['Cancun', '15:32'],
  ['Caracas', '16:32'],
  ['Cayenne', '17:32'],
  ['Chicago', '14:32'],
  ['Chihuahua', '14:32'],
  ['Costa Rica', '14:32'],
  ['Denver', '13:32'],
  ['Detroit', '15:32'],
]

/** The page: regions on the left, the chosen region's places with each one's time on the right, scrolling. Tapping a
 * place sets it. */
export function TimeZonePage({ region = 'America', places = PLACES }: { region?: string; places?: [string, string][] }) {
  return (
    <Frame tab="settings" title={<Back>Time zone</Back>}>
      <div className="grid h-full grid-cols-[250px_1fr] gap-3">
        <div className="grid grid-cols-2 content-start gap-2">
          {REGIONS.map((r) => (
            <button key={r} className={`btn h-[64px] text-[16px]! ${r === region ? chosen : ''}`}>{r}</button>
          ))}
        </div>
        <div className="card relative flex flex-col overflow-hidden p-0!">
          {places.map(([place, time], i) => {
            const on = `${region}/${place.replace(' ', '_')}` === ZONE
            return (
              <div key={place} className={`flex h-[52px] flex-none items-center gap-3 px-4 ${i ? 'border-t border-line' : ''} ${on ? 'bg-accent-tint' : ''}`}>
                <span className={`min-w-0 flex-1 truncate text-[16px] ${on ? 'font-bold text-accent-ink' : 'font-semibold'}`}>{place}</span>
                <span className={`num text-[15px] ${on ? 'text-accent-ink' : 'text-ink-2'}`}>{time}</span>
                <span className="w-[20px]">{on && <Check size={20} className="text-accent-ink" />}</span>
              </div>
            )
          })}
          {/* Where the list is scrolled to. */}
          <div className="absolute top-[70px] right-[3px] h-[60px] w-[4px] rounded-full bg-line-strong" />
        </div>
      </div>
    </Frame>
  )
}

/** The same page on a region whose places nest: Argentina's cities show under their country. */
export function TimeZonePageNested() {
  return (
    <TimeZonePage
      places={[
        ['Anchorage', '11:32'],
        ['Anguilla', '16:32'],
        ['Antigua', '16:32'],
        ['Araguaina', '17:32'],
        ['Argentina / Buenos Aires', '17:32'],
        ['Argentina / Catamarca', '17:32'],
        ['Argentina / Cordoba', '17:32'],
        ['Argentina / Jujuy', '17:32'],
      ]}
    />
  )
}

// ---- Valve Oil UI ------------------------------------------------------------------------------------------------------

const ZONES: Record<string, string[]> = {
  America: ['America/Anchorage', 'America/Chicago', 'America/Denver', 'America/Los_Angeles', 'America/New_York'],
  Europe: ['Europe/Berlin', 'Europe/London', 'Europe/Madrid'],
}

/** Settings → General with the Time zone row: the printer's zone, its time now, a select of every zone grouped by
 * region, and a button for this browser's zone when it differs. */
export function UiGeneralTimeZone({ browser = 'America/New_York' }: { browser?: string }) {
  return (
    <div className="w-[760px] bg-page p-5 text-ink">
      <SettingsCard title="General" icon={<SlidersHorizontal size={14} />}>
        <Row title="Printer name" sub="Shown in the title bar and on the touchscreen">
          <input className="field w-[280px]" defaultValue="Garage Max" />
        </Row>
        <Row title="Time zone" sub={<>The printer's clock and its update window use this. It's <span className="num">{NOW}</span> on the printer.</>}>
          <select className="field w-auto" defaultValue={ZONE} aria-label="Time zone">
            {Object.entries(ZONES).map(([region, names]) => (
              <optgroup key={region} label={region}>
                {names.map((n) => (
                  <option key={n} value={n}>{n.replace(/_/g, ' ')}</option>
                ))}
              </optgroup>
            ))}
          </select>
          {browser !== ZONE && (
            <button className="btn btn-sm"><Globe size={13} /> Use {browser.replace(/_/g, ' ')}</button>
          )}
        </Row>
        <Row title="Language" sub="For this browser">
          <select className="field w-auto"><option>Browser (English)</option></select>
        </Row>
      </SettingsCard>
    </div>
  )
}

/** The Updates screen's window, read in the printer's zone, which it names and links to. */
export function UiUpdatesWindow() {
  return (
    <div className="w-[760px] bg-page p-5 text-ink">
      <SettingsCard title="Automatic updates" icon={<Clock size={14} />}>
        <div className="flex items-center gap-3 py-1">
          <div className="min-w-0 flex-1">
            <div className="font-medium">Update window</div>
            <div className="text-[12.5px] text-ink-3">Automatic updates start only between these hours.</div>
            <div className="text-[12.5px] text-ink-3">
              In the printer's time zone, {ZONE}.
              <a className="ml-1 font-medium text-accent hover:underline" href="#/settings/general">Change</a>
            </div>
          </div>
          <select className="field w-auto" defaultValue="hours"><option value="hours">Set hours</option></select>
        </div>
        <div className="flex items-center justify-end gap-2 pt-2">
          <select className="field w-auto"><option>02:00</option></select>
          <span className="text-ink-2">to</span>
          <select className="field w-auto"><option>06:00</option></select>
        </div>
      </SettingsCard>
    </div>
  )
}

export const TIME_ZONE = {
  'settings-about-time-zone': SettingsAboutTimeZone,
  'time-zone': () => <TimeZonePage />,
  'time-zone-nested': TimeZonePageNested,
  'ui-general-time-zone': () => <UiGeneralTimeZone />,
  'ui-updates-window': UiUpdatesWindow,
}
