import { useEffect, useRef, useState } from 'react'
import { Globe, Monitor, Moon, RotateCcw, SlidersHorizontal, Sun, TriangleAlert, Upload, X } from 'lucide-react'
import { confirm, Segmented } from '../ui'
import { attempt, toast } from '../toast'
import { setTheme, useThemePreference } from '../../lib/theme'
import { deleteItem, getItem, VALVE_OIL_UI } from '../../state/database'
import { Row, SettingsCard, TextField, UiToggleRow } from './common'
import { useUiSetting } from './fluidd'
import { browserLanguage, LANGUAGES, languageStore, locale, setLanguage, t, type LangChoice } from '../../i18n'
import { useStore } from '../../lib/store'
import { poll, statusRequest, valveOil } from '../../state/valve-oil'
import { voBrowserTimezone, VoStatusRequestError } from '../../qidi/vo-status'
import { errorText } from '../../lib/browser'
import { parseTimeZone, zoneClock, zoneGroups, zoneLabel, type TimeZoneStatus } from './time-zone'
import { clockPick, type ClockPick } from './clock'
import { pickClock, printerClock } from '../../state/printer-clock'
import { ICON_MAX_BYTES, iconFileProblem, iconHref, isSvgIcon, PALETTE } from '../../lib/identity'
import type { MessageKey } from '../../i18n'
import { previewColor, useAccentColor, useCurrentIcon, useIcon } from '../../state/identity'
import { fmtBytes } from '../../lib/format'

export function GeneralSettings() {
  const theme = useThemePreference()
  const [name, setName] = useUiSetting('general.instanceName')
  const model = useStore(valveOil, (s) => s.status?.printer.name ?? '')

  return (
    <>
      <SettingsCard title={t('settings.general.title')} icon={<SlidersHorizontal size={14} />}>
        <Row title={t('settings.general.printer_name')} sub={t('settings.general.printer_name_sub')} wide>
          <TextField value={name} onSave={setName} placeholder={model} label={t('settings.general.printer_name')} />
        </Row>
        <TimeZoneRow />
        <ColorRow />
        <IconRow />
        <LanguageRow />
        <ClockRow />
        <Row title={t('settings.general.theme')} sub={t('settings.general.theme_sub')}>
          <Segmented
            label={t('settings.general.theme')}
            value={theme}
            onChange={setTheme}
            options={[
              { value: 'system', label: <><Monitor size={14} /> {t('app.nav.system')}</> },
              { value: 'dark', label: <><Moon size={14} /> {t('settings.general.theme_dark')}</> },
              { value: 'light', label: <><Sun size={14} /> {t('settings.general.theme_light')}</> },
            ]}
          />
        </Row>
        <UiToggleRow path="general.confirmOnEstop" title={t('settings.general.confirm_estop')} />
      </SettingsCard>

      <SettingsCard title={t('settings.general.warnings')} icon={<TriangleAlert size={14} />} footer={t('settings.general.warnings_footer')}>
        <UiToggleRow path="warnings.warnOnCpuThrottled" title={t('settings.general.warn_cpu')} sub={t('settings.general.warn_cpu_sub')} />
        <UiToggleRow path="warnings.warnOnStepperDriverOverheating" title={t('settings.general.warn_drivers')} sub={t('settings.general.warn_drivers_sub')} />
      </SettingsCard>

      <SettingsCard title="Valve Oil UI" icon={<RotateCcw size={14} />}>
        <Row title={t('settings.general.reset')} sub={t('settings.general.reset_sub')}>
          <button className="btn btn-sm btn-danger" onClick={resetPreferences}>
            <RotateCcw size={13} /> {t('settings.general.reset_button')}
          </button>
        </Row>
      </SettingsCard>
    </>
  )
}

/** How often the printer's time beside its zone is read again. */
const CLOCK_MS = 15_000

/** The printer's system time zone, which its clock, the VO screen, and the update window use. Set as root by the status
 * service; this browser's zone is offered when it differs. */
function TimeZoneRow() {
  const [status, setStatus] = useState<TimeZoneStatus | null>(null)
  // An older Valve Oil, whose status service doesn't set the zone.
  const [absent, setAbsent] = useState(false)
  const [saving, setSaving] = useState(false)
  const [now, setNow] = useState(() => new Date())
  const [browser] = useState(voBrowserTimezone)

  useEffect(() => {
    const controller = new AbortController()
    statusRequest('/time-zone', 'GET', controller.signal)
      .then((v) => setStatus(parseTimeZone(v)))
      .catch((e) => {
        if (e instanceof VoStatusRequestError && e.status === 404) setAbsent(true)
      })
    const timer = setInterval(() => setNow(new Date()), CLOCK_MS)
    return () => (controller.abort(), clearInterval(timer))
  }, [])

  if (absent) return null
  const set = async (zone: string) => {
    if (!status || zone === status.zone || saving) return
    setSaving(true)
    try {
      const parsed = parseTimeZone(await statusRequest('/time-zone', 'POST', undefined, { zone }))
      if (parsed) setStatus(parsed)
      setNow(new Date())
      // The Updates screen reads its window in this zone.
      void poll()
    } catch (e) {
      toast(t('settings.general.time_zone_error', { error: errorText(e) }), 'error')
    } finally {
      setSaving(false)
    }
  }
  const clock = status && zoneClock(status.zone, locale(), now)
  const offered = status && browser && browser !== status.zone && status.zones.includes(browser) ? browser : null
  return (
    <Row id="time-zone" title={t('settings.general.time_zone')} sub={clock ? t('settings.general.time_zone_sub_clock', { time: clock }) : t('settings.general.time_zone_sub')}>
      <select className="field w-auto max-w-full" aria-label={t('settings.general.time_zone')} value={status?.zone ?? ''} disabled={!status || saving} onChange={(e) => void set(e.target.value)}>
        {!status && <option value="">…</option>}
        {status &&
          zoneGroups(status.zones, status.zone).map((group) => (
            <optgroup key={group.region} label={group.region}>
              {group.zones.map((zone) => (
                <option key={zone} value={zone}>
                  {zoneLabel(zone)}
                </option>
              ))}
            </optgroup>
          ))}
      </select>
      {offered && (
        <button className="btn btn-sm" disabled={saving} onClick={() => void set(offered)}>
          <Globe size={13} /> {t('settings.general.time_zone_use', { zone: zoneLabel(offered) })}
        </button>
      )}
    </Row>
  )
}

/** The language picker. Kept in this browser; Fluidd's language is its own. */
function LanguageRow() {
  const choice = useStore(languageStore, (s) => s.choice)
  const auto = LANGUAGES.find((l) => l.code === browserLanguage())!.name
  return (
    <Row title={t('settings.general.language')} sub={t('settings.general.language_sub')}>
      <select className="field w-auto" aria-label={t('settings.general.language')} value={choice} onChange={(e) => void setLanguage(e.target.value as LangChoice)}>
        <option value="auto">{t('settings.general.language_auto', { name: auto })}</option>
        {LANGUAGES.map((l) => (
          <option key={l.code} value={l.code}>
            {l.name}
          </option>
        ))}
      </select>
    </Row>
  )
}

/** The printer's 12- or 24-hour clock, which Valve Oil UI, the VO screen, and Fluidd show. Hidden on an older Valve Oil
 * whose status service has no clock. */
function ClockRow() {
  const clock = useStore(printerClock, (s) => s)
  const [saving, setSaving] = useState(false)
  if (!clock) return null
  const sample = (hours: 12 | 24) => new Date(2000, 0, 1, 15, 4).toLocaleTimeString(locale(hours), { hour: 'numeric', minute: '2-digit' })
  const pick = async (choice: ClockPick) => {
    setSaving(true)
    try {
      await pickClock(choice)
    } catch (e) {
      toast(t('settings.general.clock_error', { error: errorText(e) }), 'error')
    } finally {
      setSaving(false)
    }
  }
  return (
    <Row title={t('settings.general.clock')} sub={t('settings.general.clock_sub')}>
      <select className="field w-auto" aria-label={t('settings.general.clock')} value={clockPick(clock)} disabled={saving} onChange={(e) => void pick(e.target.value as ClockPick)}>
        <option value="zone">{t('settings.general.clock_zone', { example: sample(clock.zone_hours) })}</option>
        <option value="12">{t('settings.general.clock_12', { example: sample(12) })}</option>
        <option value="24">{t('settings.general.clock_24', { example: sample(24) })}</option>
      </select>
    </Row>
  )
}

/** The accent color: shown while it's picked, saved once the picker closes. */
function ColorRow() {
  const [color, setColor] = useAccentColor()
  const [draft, setDraft] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const save = useRef(setColor)
  save.current = setColor

  useEffect(() => {
    const el = input.current
    if (!el) return
    // React's onChange follows every move of the picker; the native change event comes once it closes.
    const commit = () => {
      const picked = el.value
      void attempt(() => save.current(picked)).finally(() => {
        setDraft((d) => (d === picked ? null : d))
        previewColor(null)
      })
    }
    el.addEventListener('change', commit)
    return () => {
      el.removeEventListener('change', commit)
      previewColor(null)
    }
  }, [])

  return (
    <Row title={t('settings.general.color')} sub={t('settings.general.color_sub')}>
      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={t('settings.general.palette')}>
        {PALETTE.map((p) => {
          const name = t(`settings.general.palette_colors.${p.id}` as MessageKey)
          const on = (draft ?? color) === p.hex
          return (
            <button
              key={p.id}
              type="button"
              className={`h-6 w-6 cursor-pointer rounded-full border border-line ${on ? 'ring-2 ring-ink ring-offset-2 ring-offset-[var(--surface)]' : ''}`}
              style={{ background: p.hex }}
              title={name}
              aria-label={name}
              aria-pressed={on}
              onClick={() => (setDraft(null), previewColor(null), void attempt(() => setColor(p.hex)))}
            />
          )
        })}
      </div>
      <input
        ref={input}
        type="color"
        className="h-8 w-12 cursor-pointer rounded-md border-0 bg-transparent p-0"
        aria-label={t('settings.general.color')}
        // i18n-ignore: Valve Oil's amber, the default accent
        value={draft ?? color ?? '#f2b05a'}
        onChange={(e) => (setDraft(e.target.value), previewColor(e.target.value))}
      />
      <button className="btn btn-sm" disabled={!color} onClick={() => void attempt(() => setColor(null))}>
        <RotateCcw size={13} /> {t('settings.general.color_default')}
      </button>
    </Row>
  )
}

/** Whether the browser can draw `href` as an image, which a broken SVG file fails. */
const drawable = (href: string) =>
  new Promise<boolean>((resolve) => {
    const img = new Image()
    img.onload = () => resolve(true)
    img.onerror = () => resolve(false)
    img.src = href
  })

/** The tab icon: an SVG file kept on the printer, used only as an image, never put into the page. */
function IconRow() {
  const [icon, setIcon] = useIcon()
  const shown = useCurrentIcon()
  const input = useRef<HTMLInputElement>(null)

  const pick = async (file: File | undefined) => {
    if (!file) return
    const problem = iconFileProblem(file)
    if (problem === 'type') return toast(t('settings.general.icon_not_svg', { name: file.name }), 'error')
    if (problem === 'size') return toast(t('settings.general.icon_too_large', { name: file.name, size: fmtBytes(ICON_MAX_BYTES) }), 'error')
    const text = await file.text()
    if (!isSvgIcon(text) || !(await drawable(iconHref(text)))) return toast(t('settings.general.icon_unreadable', { name: file.name }), 'error')
    await attempt(() => setIcon(text))
  }

  return (
    <Row title={t('settings.general.icon')} sub={t('settings.general.icon_sub', { size: fmtBytes(ICON_MAX_BYTES) })}>
      <img src={shown} alt={t('settings.general.icon_preview')} width={28} height={28} className="h-7 w-7 flex-none object-contain" />
      <button className="btn btn-sm" onClick={() => input.current?.click()}>
        <Upload size={13} /> {t('settings.general.icon_upload')}
      </button>
      {icon && (
        <button className="btn btn-sm" onClick={() => void attempt(() => setIcon(null))}>
          <X size={13} /> {t('common.remove')}
        </button>
      )}
      <input ref={input} type="file" accept=".svg,image/svg+xml" hidden onChange={(e) => (void pick(e.target.files?.[0]), (e.target.value = ''))} />
    </Row>
  )
}

// localStorage keys that aren't preferences: the dev server's Moonraker address, and this printer's name, color, and
// icon as last shown, which the reset leaves as they are.
const KEEP = new Set(['vo-moonraker', 'vo-identity'])
// Database keys the reset leaves: the printer's color and icon (identity.color, identity.icon) and the VO screen's
// brightness and sleep (vo_screen.*), which aren't one browser's preferences.
const KEEP_DB = new Set(['identity', 'vo_screen'])

async function resetPreferences() {
  const ok = await confirm({
    title: t('settings.general.reset'),
    body: t('settings.general.reset_confirm'),
    confirm: t('settings.general.reset_button'),
    danger: true,
  })
  if (!ok) return
  await attempt(async () => {
    const stored = await getItem<Record<string, unknown>>(VALVE_OIL_UI)
    for (const key of Object.keys(stored ?? {})) if (!KEEP_DB.has(key)) await deleteItem(VALVE_OIL_UI, key)
    try {
      for (const key of Object.keys(localStorage)) if (key.startsWith('vo-') && !KEEP.has(key)) localStorage.removeItem(key)
    } catch {
      // Private browsing can refuse storage; there's nothing kept there then.
    }
    // Screens keep what they read when the page loaded, so start again from the defaults.
    location.reload()
  })
}
