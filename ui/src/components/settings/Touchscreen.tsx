import { Tablet } from 'lucide-react'
import { useEffect } from 'react'
import { Card, Choices, confirm, Spinner, Notice } from '../ui'
import { Slider } from '../control/common'
import { toast } from '../toast'
import { errorText } from '../../lib/browser'
import { BRIGHTNESS_MIN, SCREENSAVERS, SLEEP_CHOICES, useVoScreenBrightness, useVoScreenCaselightSleep, useVoScreenSaver, useVoScreenSleep, useVoScreenSleepDuringPrint } from '../../state/vo-screen-settings'
import { useBox } from '../../state/box'
import { clearScreenError, screenSwitchDisabled, screenSwitching, switchScreen, useValveOil, watchValveOil } from '../../state/valve-oil'
import { VO_SCREEN_SWITCH_BLOCKERS, voSentence, type VoScreen, type VoScreenApp, type VoStatusBlocker } from '../../qidi/vo-status'
import { t, type MessageKey } from '../../i18n'
import { Row, ToggleRow, WaitingCard } from './common'

// Which app owns the printer's touchscreen: the VO screen, Valve Oil's own, or QIDI's. The choice is the status
// service's (POST api/screen), which runs the installer's switch: it stops the app that runs, records the choice, and
// starts the chosen one. The VO screen offers the same switch; Fluidd and QIDI's app don't. Below it, the VO screen's
// brightness, sleep, and screensaver, which it reads from Moonraker's database and changes there too
// (state/vo-screen-settings.ts).

const APPS: VoScreenApp[] = ['valve_oil', 'qidi']
const appName = (app: VoScreenApp) => t(`settings.touchscreen.name.${app}` as MessageKey)

// A reason worded here, or else as the printer says it.
function blockedText(blockedBy: VoStatusBlocker[]) {
  if (blockedBy.length === 0) return t('settings.touchscreen.blocked.none')
  return blockedBy
    .map((b) =>
      VO_SCREEN_SWITCH_BLOCKERS.includes(b.code)
        ? t(`settings.touchscreen.blocked.code.${b.code}` as MessageKey)
        : b.code === 'recovery_required'
          ? voSentence(b.message)
          : t('settings.touchscreen.blocked.other', { message: b.message }),
    )
    .join(' ')
}

async function choose(screen: VoScreen, use: VoScreenApp) {
  const kind = use === screen.selected ? 'retry' : use
  const ok = await confirm({
    title: t(`settings.touchscreen.confirm.${kind}.title` as MessageKey),
    body: t(`settings.touchscreen.confirm.${kind}.body` as MessageKey),
    confirm: t('settings.touchscreen.confirm.button'),
  })
  if (ok) switchScreen(use)
}

/** Saves one of the VO screen's settings, and says so when the printer refuses it. */
async function saveDisplay<T>(save: (v: T) => Promise<void>, value: T) {
  try {
    await save(value)
  } catch (e) {
    toast(t('settings.touchscreen.display_failed', { error: errorText(e) }), 'error')
  }
}

function DisplaySettings() {
  const [level, setLevel, levelLoaded] = useVoScreenBrightness()
  const [sleep, setSleep, sleepLoaded] = useVoScreenSleep()
  const [sleepDuringPrint, setSleepDuringPrint, sleepDuringPrintLoaded] = useVoScreenSleepDuringPrint()
  const [saver, setSaver, saverLoaded] = useVoScreenSaver()
  const [caselightSleep, setCaselightSleep, caselightSleepLoaded] = useVoScreenCaselightSleep()
  // Spools shows the Box's spools, so it's offered only with a Box, as the VO screen offers it.
  const boxes = useBox().boxCount > 0
  return (
    <div className="grid divide-y divide-line border-t border-line pt-3">
      <Row title={t('settings.touchscreen.brightness')} sub={t('settings.touchscreen.brightness_sub')} wide>
        <Slider
          value={level}
          min={BRIGHTNESS_MIN}
          max={100}
          step={5}
          disabled={!levelLoaded}
          label={t('settings.touchscreen.brightness')}
          format={(v) => `${v}%`}
          onCommit={(v) => void saveDisplay(setLevel, v)}
        />
      </Row>
      <Row title={t('settings.touchscreen.sleep')} sub={t('settings.touchscreen.sleep_sub')}>
        <Choices
          value={sleepLoaded ? sleep : null}
          disabled={!sleepLoaded}
          options={SLEEP_CHOICES.map((minutes) => ({
            value: minutes,
            label: minutes === 0 ? t('settings.touchscreen.sleep_never') : t('settings.touchscreen.sleep_minutes', { minutes }),
          }))}
          onChange={(v) => void saveDisplay(setSleep, v)}
        />
      </Row>
      <ToggleRow
        title={t('settings.touchscreen.sleep_during_print')}
        sub={t('settings.touchscreen.sleep_during_print_sub')}
        checked={sleepDuringPrint}
        disabled={!sleepDuringPrintLoaded}
        onChange={(v) => void saveDisplay(setSleepDuringPrint, v)}
      />
      <Row title={t('settings.touchscreen.screensaver')} sub={t('settings.touchscreen.screensaver_sub')}>
        <Choices
          value={saverLoaded ? saver : null}
          disabled={!saverLoaded}
          options={SCREENSAVERS.filter((s) => s !== 'spools' || boxes || saver === 'spools').map((s) => ({
            value: s,
            label: t(`settings.touchscreen.screensaver_name.${s}` as MessageKey),
          }))}
          onChange={(v) => void saveDisplay(setSaver, v)}
        />
      </Row>
      <ToggleRow
        title={t('settings.touchscreen.caselight_sleep')}
        sub={t('settings.touchscreen.caselight_sleep_sub')}
        checked={caselightSleep}
        disabled={!caselightSleepLoaded}
        onChange={(v) => void saveDisplay(setCaselightSleep, v)}
      />
    </div>
  )
}

export function TouchscreenSettings() {
  useEffect(watchValveOil, [])
  const s = useValveOil()
  const screen = s.status?.screen
  if (!screen)
    return (
      <WaitingCard title={t('settings.touchscreen.title')} icon={<Tablet size={14} />} waiting={!s.status && !s.unavailable}>
        {s.status ? t('settings.touchscreen.not_reported') : s.unavailable ? t('settings.touchscreen.unavailable') : t('settings.touchscreen.loading')}
      </WaitingCard>
    )

  const switching = screenSwitching(s) || s.screenRequest != null
  const disabled = screenSwitchDisabled(s)
  const job = s.status?.job?.kind === 'screen' ? s.status.job : null
  const failed = job?.state === 'failed' ? job.message : ''
  const blocked = !screen.switch.allowed && !switching ? blockedText(screen.switch.blocked_by) : ''
  const state = switching ? 'switching' : screen.fallback ? 'fallback' : screen.running ?? 'none'

  return (
    <Card title={t('settings.touchscreen.title')} icon={<Tablet size={14} />}>
      <div className="grid gap-3">
        <div className="flex items-center gap-2 font-semibold">
          {switching && <Spinner size={14} />}
          {t(`settings.touchscreen.state.${state}` as MessageKey)}
        </div>

        {screen.fallback && (
          <Notice tone="warn">
            <div>{t(`settings.touchscreen.fallback.${screen.fallback.reason}` as MessageKey)}</div>
            {screen.fallback.error && <div className="mt-1 font-mono text-[12px] break-words">{screen.fallback.error}</div>}
            <button className="btn btn-sm mt-2" disabled={disabled || screen.switch.to !== 'valve_oil' || !screen.switch.allowed} onClick={() => choose(screen, 'valve_oil')}>
              {s.screenRequest === 'valve_oil' && <Spinner size={12} />}
              {t('settings.touchscreen.try_again')}
            </button>
          </Notice>
        )}

        <div className="grid gap-2 sm:grid-cols-2" role="radiogroup" aria-label={t('settings.touchscreen.title')}>
          {APPS.map((app) => {
            const chosen = screen.selected === app
            const off = disabled || chosen || !screen.switch.allowed || (app === 'valve_oil' && !screen.installed)
            return (
              <button
                key={app}
                type="button"
                role="radio"
                aria-checked={chosen}
                disabled={off && !chosen}
                onClick={() => !off && choose(screen, app)}
                className={`grid content-start gap-1 rounded-xl px-3.5 py-3 text-left disabled:opacity-60 ${chosen ? 'bg-accent-tint shadow-[inset_0_0_0_1px_var(--accent)]' : 'shadow-[inset_0_0_0_1px_var(--line)] hover:bg-hover'}`}
              >
                <span className="flex flex-wrap items-center gap-1.5">
                  <span className={`font-semibold ${chosen ? 'text-accent-ink' : ''}`}>{appName(app)}</span>
                  {s.screenRequest === app && <Spinner size={12} />}
                  {chosen && <span className="pill tone-accent py-0.5!">{t('settings.touchscreen.chosen')}</span>}
                  {screen.running === app && <span className="pill tone-good py-0.5!">{t('settings.touchscreen.running')}</span>}
                </span>
                <span className="text-[12.5px] text-ink-3">{t(`settings.touchscreen.sub.${app}` as MessageKey)}</span>
                {app === 'valve_oil' && !screen.installed && <span className="text-[12.5px] text-ink-2">{t('settings.touchscreen.not_installed')}</span>}
              </button>
            )
          })}
        </div>

        {blocked && <div className="text-[12.5px] text-ink-3">{blocked}</div>}
        {failed && !switching && <Notice tone="bad">{t('settings.touchscreen.switch_failed', { error: voSentence(failed) })}</Notice>}
        {s.screenError && (
          <Notice tone="bad" onClose={clearScreenError}>
            {s.screenBlockedBy.length ? blockedText(s.screenBlockedBy) : t('settings.touchscreen.switch_failed', { error: s.screenError })}
          </Notice>
        )}

        <DisplaySettings />
      </div>
      <div className="mt-3 border-t border-line pt-2.5 text-[12px] text-ink-3">{t('settings.touchscreen.footer')}</div>
    </Card>
  )
}
