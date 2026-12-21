import { useEffect, useRef, useState } from 'react'
import { CircleCheck, Cpu, Download, ExternalLink, Info, LoaderCircle, RefreshCw, TriangleAlert } from 'lucide-react'
import { Card, Dialog, KV, Notice } from '../components/ui'
import { DashboardPage, regionPage, type Placement } from '../dashboard'
import { JobView, RunningBox } from '../components/settings/job-view'
import { PendingToggleRow } from '../components/settings/common'
import { fmtDateTime, fmtTime } from '../lib/format'
import { InstallStepsCard, InstallerLogsCard, dismissedInstall, visibleInstall } from '../components/updates/Install'
import { ReportRow } from '../components/updates/Report'
import { UninstallRow, blockedText } from '../components/updates/Uninstall'
import { CardRow } from '../components/updates/CardRow'
import { client } from '../state/printer'
import { href } from '../lib/router'
import { useMedia } from '../lib/browser'
import { UTC_ZONE, zoneLabel } from '../components/settings/time-zone'
import {
  VO_CHECK_HOURS,
  voBrowserTimezone,
  voHourLabel,
  voUpdateWindowLabel,
  voUpdateWindowValid,
  type VoBoardBadge,
  type VoBoardView,
  type VoCheckHours,
  type VoStatusBoard,
  type VoStatusPending,
  type VoStatusUpdateWindow,
  type VoStatusView,
  type VoUpdateView,
  type VoUpdateWindowHours,
} from '../qidi/vo-status'
import {
  autoUpdateDisabled,
  checkNow,
  checkNowDisabled,
  clearAutoUpdateError,
  clearCheckHoursError,
  clearCheckNowError,
  clearExperimentalError,
  clearUpdateNowError,
  clearWindowError,
  dismissUpdate,
  reconnecting,
  reconnectingLongMinutes,
  setAutoUpdate,
  setCheckHours,
  setExperimentalUpdates,
  setUpdateWindow,
  shownUpdate,
  updateNow,
  updateNowDisabled,
  useValveOil,
  useValveOilView,
  watchValveOil,
  type ValveOilState,
} from '../state/valve-oil'
import { t, type MessageKey } from '../i18n'

// The wording is the Fluidd fork's (app.vo_valve_oil in src/locales/en.yaml there); keep the two in step.

/** A time later today as just the time, and one on another day with its date. */
const fmtSoon = (ms: number) => (new Date(ms).toDateString() === new Date().toDateString() ? fmtTime(ms) : fmtDateTime(ms))

function reconnectText(s: ValveOilState) {
  const minutes = reconnectingLongMinutes(s)
  return minutes != null ? t('updates.reconnecting_long', { count: minutes }) : t('updates.reconnecting')
}

const BOARD_TONE: Record<VoBoardBadge, string> = {
  current: 'tone-good',
  needs_image: 'tone-accent',
  after_firmware: 'tone-accent',
  unrecognized_firmware: 'tone-warn',
  unrecognized_bootloader: 'tone-warn',
  held: 'tone-muted',
  unknown: 'tone-muted',
}
// The builds a board's firmware can be, as the printer names them, that are said beside it: Valve Oil's own build
// ('patched') isn't, nor one this page doesn't know.
const BOARD_BUILDS = ['qidi', 'stock', 'superseded']

function boardFirmwareText(board: VoStatusBoard) {
  const version = board.firmware ? t('updates.boards.firmware', { version: board.firmware }) : t('updates.boards.firmware_unread')
  const build = board.build && BOARD_BUILDS.includes(board.build) ? t(`updates.boards.build.${board.build}` as MessageKey) : undefined
  return build ? `${version} · ${build}` : version
}

function boardExplanation(board: VoBoardView) {
  if (board.note === 'after_firmware')
    return board.noteVersion ? t('updates.boards.note.after_firmware_version', { version: board.noteVersion }) : t('updates.boards.note.after_firmware')
  return board.note ? t(`updates.boards.note.${board.note}`) : ''
}

function waitingText(item: VoStatusPending, boards: VoStatusBoard[]) {
  switch (item.kind) {
    case 'release':
      if (item.reinstall) return t('updates.waiting.reinstall')
      if (!item.version) return t('updates.waiting.release_new')
      return item.current ? t('updates.waiting.release_current', { version: item.version, current: item.current }) : `Valve Oil ${item.version}`
    case 'firmware':
      if (!item.version) return t('updates.waiting.firmware_new')
      return item.current ? t('updates.waiting.firmware_current', { version: item.version, current: item.current }) : t('updates.waiting.firmware', { version: item.version })
    default: {
      const name = boards.find((b) => b.id === item.board)?.name ?? item.board
      return name ? t('updates.waiting.board', { name }) : t('updates.waiting.board_unnamed')
    }
  }
}

function noticeText(view: VoStatusView) {
  // Firmware takes the printer out of use for longer, which the notice adds.
  const busy = view.firmwareWaiting ? ` ${t('updates.notice.firmware_busy')}` : ''
  switch (view.notice) {
    // Installing the installed release again says so, rather than "the update".
    case 'auto_off':
      return view.reinstall ? t('updates.notice.auto_off_reinstall') : t('updates.notice.auto_off')
    case 'blocked':
      return t(view.reinstall ? 'updates.notice.blocked_reinstall' : 'updates.notice.blocked', { reasons: view.reasons.join('; ') })
    case 'window': {
      const hours = view.updateWindow?.hours
      const window = `${hours ? voUpdateWindowLabel(hours) : ''} ${view.updateWindow?.timezone ?? 'UTC'}`
      return view.reinstall ? t('updates.notice.window_reinstall', { window }) : t('updates.notice.window', { window }) + busy
    }
    case 'next_check': {
      if (view.nextCheckAt != null) {
        const time = fmtSoon(view.nextCheckAt)
        return view.reinstall ? t('updates.notice.next_check_reinstall_at', { time }) : t('updates.notice.next_check_at', { time }) + busy
      }
      return view.reinstall ? t('updates.notice.next_check_reinstall') : t('updates.notice.next_check') + busy
    }
    default:
      return ''
  }
}

function confirmText(view: VoStatusView): { text: string; strong: boolean } {
  const release = view.waiting.find((item) => item.kind === 'release')
  if (view.updateNow.action === 'continue') return { strong: true, text: t('updates.confirm.continue') }
  if (view.updateNow.action === 'finish') return { strong: true, text: t('updates.confirm.finish') }
  if (view.firmwareWaiting) return { strong: true, text: t('updates.confirm.firmware') }
  if (release?.reinstall && release.version) return { strong: false, text: t('updates.confirm.reinstall', { version: release.version }) }
  return {
    strong: false,
    text: release?.version && !release.reinstall ? t('updates.confirm.install_version', { version: release.version }) : t('updates.confirm.install_latest'),
  }
}

export function UpdatesScreen() {
  useEffect(watchValveOil, [])
  const s = useValveOil()
  const view = useValveOilView()
  const wide = useMedia('(min-width: 1024px)')
  const extraWide = useMedia('(min-width: 1280px)')
  const [dismissedInstallId, setDismissedInstallId] = useState(dismissedInstall)
  const columns = !wide ? 1 : extraWide ? 5 : 2
  const left = extraWide ? 3 : 1

  const progress = s.status?.progress ?? null
  const hasSteps = !!view && visibleInstall(progress, dismissedInstallId)
  const ids = !view ? ['status'] : [
    ...(hasSteps ? ['steps'] : []),
    'release', ...(view.boards.length ? ['boards'] : []), 'logs',
  ]
  const placements: Placement[] = ids.map((id, y) => ({
    id, x: wide && (id === 'boards' || id === 'logs') ? left : 0,
    y, width: wide ? id === 'status' || id === 'steps' ? columns : id === 'boards' || id === 'logs' ? columns - left : left : 1,
    sizing: 'intrinsic',
  }))
  const definition = regionPage({
    route: 'updates', title: t('updates.title'),
    regions: {
      status: () => (
        <Card>
          <div className="flex items-start gap-2.5 text-ink-2">
            {reconnecting(s) ? <LoaderCircle size={16} className="spin mt-0.5 flex-none" /> : <Info size={16} className="mt-0.5 flex-none text-ink-3" />}
            <span>{reconnecting(s) ? reconnectText(s) : s.unavailable ? t('updates.unavailable') : t('updates.loading')}</span>
          </div>
          {s.expectUpdate && reconnecting(s) && !hasSteps && <div className="mt-2 font-medium text-warn">{t('updates.dont_power_off')}</div>}
        </Card>
      ),
      steps: () => <InstallStepsCard progress={progress} onDismiss={setDismissedInstallId} />,
      release: () => view && <ValveOilCard s={s} view={view} />,
      boards: () => view && <BoardsCard view={view} />,
      logs: () => <InstallerLogsCard progress={progress} />,
    },
    grid: { mode: 'flow', columns, gap: 14, placements },
  })
  return <DashboardPage definition={definition} />
}

// The hours offered when a window is first set, before it's saved.
const SUGGESTED_HOURS: VoUpdateWindowHours = { start: 2, end: 6 }
const HOURS = Array.from({ length: 24 }, (_, hour) => hour)
const isUtc = (zone: string | null) => zone == null || zone === 'UTC' || zone === UTC_ZONE
const sameHours = (a: VoUpdateWindowHours | null, b: VoUpdateWindowHours | null) => (a == null || b == null ? a === b : a.start === b.start && a.end === b.end)

/** The hours automatic updates start in, read in the printer's time zone, which Settings → General sets; edits are kept
 * here until saved. */
function UpdateWindow({ window, disabled, pending, error }: { window: VoStatusUpdateWindow; disabled: boolean; pending: boolean; error: string }) {
  // undefined while not edited; null for any time.
  const [draft, setDraft] = useState<VoUpdateWindowHours | null | undefined>(undefined)
  const [browser] = useState(voBrowserTimezone)
  const hours = draft === undefined ? window.hours : draft
  const changed = draft !== undefined && !sameHours(draft, window.hours)
  const valid = hours == null || voUpdateWindowValid(hours)
  // A window saved while the printer is on UTC is saved with this browser's zone, which the printer takes while
  // nothing has set its zone.
  const savesBrowserTimezone = isUtc(window.timezone) && browser != null && !isUtc(browser)
  const wasPending = useRef(pending)
  useEffect(() => {
    // Saved: show the window as the printer now has it.
    if (wasPending.current && !pending && !error) setDraft(undefined)
    wasPending.current = pending
  }, [pending, error])

  const timezoneText =
    changed && savesBrowserTimezone
      ? t('updates.window.timezone.this_browser', { timezone: browser })
      : t('updates.window.timezone.printer', { timezone: zoneLabel(window.timezone ?? UTC_ZONE) })
  const setHours = (change: Partial<VoUpdateWindowHours>) => setDraft({ ...(hours ?? SUGGESTED_HOURS), ...change })
  const save = () => {
    if (!changed || !valid) return
    void setUpdateWindow({ window: hours, ...(hours && savesBrowserTimezone && browser ? { timezone: browser } : {}) })
  }
  const hourSelect = (value: number, label: string, onChange: (hour: number) => void) => (
    <select className="field w-auto" aria-label={label} value={value} disabled={disabled} onChange={(e) => onChange(Number(e.target.value))}>
      {HOURS.map((hour) => (
        <option key={hour} value={hour}>
          {voHourLabel(hour)}
        </option>
      ))}
    </select>
  )

  return (
    <div className="grid gap-2 py-1">
      <div className="flex items-center gap-3">
        <div className="min-w-0 flex-1">
          <div className="font-medium">{t('updates.window.title')}</div>
          {hours && (
            <div className="text-[12.5px] text-ink-3">
              {timezoneText}
              <a className="ml-1 font-medium text-accent hover:underline" href={href('settings', 'general')}>
                {t('updates.window.change_timezone')}
              </a>
            </div>
          )}
        </div>
        <select
          className="field w-auto"
          aria-label={t('updates.window.title')}
          value={hours ? 'hours' : 'any'}
          disabled={disabled}
          onChange={(e) => setDraft(e.target.value === 'hours' ? (hours ?? window.hours ?? { ...SUGGESTED_HOURS }) : null)}
        >
          <option value="any">{t('updates.window.any_time')}</option>
          <option value="hours">{t('updates.window.set_hours')}</option>
        </select>
      </div>
      {(hours || changed) && (
        <div className="flex flex-wrap items-center justify-end gap-2">
          {hours && (
            <>
              {hourSelect(hours.start, t('updates.window.start_hour'), (start) => setHours({ start }))}
              <span className="text-ink-2">{t('updates.window.to')}</span>
              {hourSelect(hours.end, t('updates.window.end_hour'), (end) => setHours({ end }))}
            </>
          )}
          {changed && (
            <>
              <button className="btn btn-sm btn-primary" disabled={disabled || !valid} onClick={save}>
                {pending && <LoaderCircle size={13} className="spin" />}
                {t('common.save')}
              </button>
              <button className="btn btn-sm" disabled={pending} onClick={() => setDraft(undefined)}>
                {t('common.cancel')}
              </button>
            </>
          )}
        </div>
      )}
      {!valid && <div className="text-right text-[12px] text-bad">{t('updates.window.invalid')}</div>}
      {error && (
        <Notice tone="bad" onClose={clearWindowError}>
          {t('updates.window.error', { error })}
        </Notice>
      )}
    </div>
  )
}

function ValveOilCard({ s, view }: { s: ValveOilState; view: VoStatusView }) {
  const [confirm, setConfirm] = useState(false)
  const update = shownUpdate(view, s.dismissed)
  const disabled = updateNowDisabled(s)
  const confirmation = confirmText(view)
  const notice = view.notice !== 'none' && !view.updating ? noticeText(view) : ''
  const actionLabel = view.updateNow.action === 'continue' ? t('updates.card.continue') : t('updates.card.update_now')
  const recoveryRequired = view.updateNow.blockedBy.some((b) => b.code === 'recovery_required')
  const releaseNotes = view.waiting.find((item) => item.kind === 'release' && item.notes.length > 0)

  return (
    <Card>
      <div className="flex flex-wrap items-start gap-x-3 gap-y-2">
        <div className="min-w-0 flex-1">
          <div className="section-label">Valve Oil{view.printerName ? ` · ${view.printerName}` : ''}</div>
          <div className="mt-1 flex items-center gap-2.5 text-[22px] font-bold tracking-[-0.01em]">
            {view.updating || !s.fresh ? (
              <LoaderCircle size={22} className="spin flex-none text-accent-ink" />
            ) : view.waiting.length > 0 || view.sourceChanged ? (
              <Download size={22} className="flex-none text-accent-ink" />
            ) : (
              <CircleCheck size={22} className="flex-none text-good" />
            )}
            {/* Until this screen's own answer arrives, what the page has may be from when it loaded, so it says nothing either way. */}
            {view.updating ? t('updates.card.updating') : !s.fresh ? t('updates.card.checking') : view.waiting.length > 0 || view.sourceChanged ? t('updates.card.waiting') : t('updates.card.up_to_date')}
          </div>
        </div>
      </div>

      <div className="mt-3 rounded-xl well px-3.5 py-1">
        <KV
          k={t('updates.card.release')}
          after={
            <>
              {view.devBuild != null && <KVNote>{view.devBuild ? t('updates.card.dev_build_commit', { commit: view.devBuild }) : t('updates.card.dev_build')}</KVNote>}
              {s.status?.auto_update.installed_build && <KVNote>{t('updates.card.installed_build', { build: /^[a-f0-9]{64}$/.test(s.status.auto_update.installed_build) ? s.status.auto_update.installed_build.slice(0, 12) : s.status.auto_update.installed_build })}</KVNote>}
              {s.status?.auto_update.available_build && <KVNote>{t('updates.card.available_build', { build: s.status.auto_update.available_build.slice(0, 12) })}</KVNote>}
            </>
          }
        >
          {view.release || t('common.unknown')}
        </KV>
        <KV k={t('updates.card.qidi_firmware')} after={view.targetFirmware && <KVNote>{t('updates.card.target_firmware', { version: view.targetFirmware })}</KVNote>}>
          {view.firmware || t('common.unknown')}
        </KV>
      </div>

      <div className="mt-2" />
      <PendingToggleRow title={t('updates.card.auto')} pending={s.autoUpdateRequest != null} checked={s.autoUpdateRequest ?? s.status?.auto_update.enabled === true} disabled={autoUpdateDisabled(s)} onChange={setAutoUpdate} />
      <PendingToggleRow title={t('updates.card.experimental')} pending={s.experimentalRequest != null} checked={s.experimentalRequest ?? s.status?.auto_update.experimental === true} disabled={autoUpdateDisabled(s) || s.status?.auto_update.experimental == null} onChange={setExperimentalUpdates} />
      <CheckHoursRow s={s} />
      {view.updateWindow && <UpdateWindow window={view.updateWindow} disabled={autoUpdateDisabled(s)} pending={s.windowPending} error={s.windowError} />}

      <CardRow
        title={t('updates.card.waiting')}
        sub={
          !s.fresh
            ? t('updates.card.checking')
            : view.waiting.length === 0
              ? t(view.sourceChanged ? 'updates.card.source_changed' : view.leavingDev ? 'updates.card.leaving_dev' : 'updates.card.nothing_waiting')
              : view.waiting.map((item) => (
                  <div key={`${item.kind}-${item.board ?? ''}-${item.version ?? ''}`} className="text-ink-2">
                    {waitingText(item, view.boards)}
                  </div>
                ))
        }
        action={
          view.updateNow.offered && (
            <button className="btn btn-primary" disabled={disabled} onClick={() => setConfirm(true)}>
              {s.updateNowPending && <LoaderCircle size={13} className="spin" />}
              {actionLabel}
            </button>
          )
        }
        note={!view.updateNow.allowed && blockedText(view.updateNow.blockedBy)}
      />
      {s.fresh && releaseNotes && <WhatsChanged item={releaseNotes} />}

      <div className="mt-1 grid gap-2 empty:hidden">
        {notice && <Notice tone={view.notice === 'next_check' || view.notice === 'window' ? 'info' : 'warn'}>{notice}</Notice>}
        {reconnecting(s) && (
          <Notice tone="info" icon={<LoaderCircle size={15} className="spin" />}>
            {reconnectText(s)}
          </Notice>
        )}
        {s.autoUpdateError && (
          <Notice tone="bad" onClose={clearAutoUpdateError}>
            {t('updates.card.auto_error', { error: s.autoUpdateError })}
          </Notice>
        )}
        {s.experimentalError && (
          <Notice tone="bad" onClose={clearExperimentalError}>
            {t('updates.card.experimental_error', { error: s.experimentalError })}
          </Notice>
        )}
        {s.updateNowError && (
          <Notice tone="bad" onClose={clearUpdateNowError}>
            {s.updateNowBlockedBy.length > 0 ? t('updates.card.update_now_blocked', { reasons: blockedText(s.updateNowBlockedBy) }) : t('updates.card.update_now_error', { error: s.updateNowError })}
          </Notice>
        )}
        {view.checkFailed != null && <Notice tone="warn">{view.checkFailed ? t('updates.card.check_failed_message', { message: view.checkFailed }) : t('updates.card.check_failed')}</Notice>}
        {update && <UpdateProgress update={update} recoveryRequired={recoveryRequired} />}
      </div>

      {view.supportIssueUrl && <ReportRow />}

      <UninstallRow s={s} />

      <CheckNowRow s={s} view={view} />

      <Dialog
        open={confirm}
        onClose={() => setConfirm(false)}
        title={actionLabel}
        footer={
          <>
            <button className="btn" onClick={() => setConfirm(false)}>
              {t('common.cancel')}
            </button>
            <button
              className="btn btn-primary"
              disabled={disabled}
              onClick={() => {
                setConfirm(false)
                updateNow()
              }}
            >
              {actionLabel}
            </button>
          </>
        }
      >
        {confirmation.strong ? (
          <Notice tone="warn" icon={<TriangleAlert size={16} />}>
            {confirmation.text}
          </Notice>
        ) : (
          <div>{confirmation.text}</div>
        )}
      </Dialog>
    </Card>
  )
}

const CHECK_HOURS_LABEL: Record<VoCheckHours, MessageKey> = {
  1: 'updates.check_hours.every_hour',
  6: 'updates.check_hours.every_6_hours',
  12: 'updates.check_hours.every_12_hours',
  24: 'updates.check_hours.once_a_day',
  168: 'updates.check_hours.once_a_week',
  720: 'updates.check_hours.once_a_month',
}

/** How often the update check asks GitHub for a new release, whether automatic updates are on or off. */
function CheckHoursRow({ s }: { s: ValveOilState }) {
  const saved = s.status?.auto_update.check_hours
  if (saved == null) return null
  const pending = s.checkHoursRequest != null
  return (
    <div className="grid gap-2 py-1">
      <div className="flex items-center gap-3">
        <div className="min-w-0 flex-1 font-medium">{t('updates.check_hours.title')}</div>
        {pending && <LoaderCircle size={15} className="spin flex-none text-ink-3" />}
        <select
          className="field w-auto"
          aria-label={t('updates.check_hours.title')}
          value={s.checkHoursRequest ?? saved}
          disabled={autoUpdateDisabled(s)}
          onChange={(e) => void setCheckHours(Number(e.target.value) as VoCheckHours)}
        >
          {VO_CHECK_HOURS.map((hours) => (
            <option key={hours} value={hours}>
              {t(CHECK_HOURS_LABEL[hours])}
            </option>
          ))}
        </select>
      </div>
      {s.checkHoursError && (
        <Notice tone="bad" onClose={clearCheckHoursError}>
          {t('updates.check_hours.error', { error: s.checkHoursError })}
        </Notice>
      )}
    </div>
  )
}

/** The waiting release's What's Changed lines from GitHub, for each release after the installed one. */
function WhatsChanged({ item }: { item: VoStatusPending }) {
  return (
    <div className="mt-2 rounded-xl well px-3.5 py-2.5">
      <div className="section-label">{t('updates.notes.title')}</div>
      <div className="mt-1.5 grid max-h-80 gap-3 overflow-y-auto pr-1">
        {item.notes.map((note) => (
          <div key={note.version}>
            <div className="font-medium">{t('updates.notes.release', { version: note.version })}</div>
            <ul className="mt-1 grid list-disc gap-0.5 pl-5 text-ink-2">
              {note.changes.map((change, i) => (
                <li key={i} className="[overflow-wrap:anywhere]">
                  {change.url ? (
                    <a className="hover:text-accent-ink hover:underline" href={change.url} target="_blank" rel="noopener noreferrer">
                      {change.title}
                    </a>
                  ) : (
                    change.title
                  )}
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      {item.notes_url && (
        <a className="btn btn-sm mt-2" href={item.notes_url} target="_blank" rel="noopener noreferrer">
          {t('updates.notes.more')} <ExternalLink size={13} />
        </a>
      )}
    </div>
  )
}

/** When the printer last checked for updates, and Check now, which checks without installing anything. */
function CheckNowRow({ s, view }: { s: ValveOilState; view: VoStatusView }) {
  const check = view.checkNow
  if (!check && !view.checkedAt) return null
  const checking = !!check?.checking || s.checkNowPending
  const when = checking ? t('updates.card.checking_now') : view.checkedAt ? t('updates.card.last_checked', { time: fmtDateTime(view.checkedAt) }) : t('updates.card.never_checked')
  return (
    <div className="mt-3 grid gap-2 border-t border-line pt-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <div className={`min-w-0 flex-1 text-[12px] ${checking ? 'shimmer text-ink-2' : 'text-ink-3'}`}>{when}</div>
        {check && (
          <button className="btn btn-sm" disabled={checkNowDisabled(s)} onClick={() => void checkNow()}>
            {checking ? <LoaderCircle size={13} className="spin" /> : <RefreshCw size={13} />}
            {t('updates.card.check_now')}
          </button>
        )}
      </div>
      {check && !checking && !check.allowed && !view.updating && <div className="text-right text-[12px] text-ink-3">{blockedText(check.blockedBy)}</div>}
      {check?.failed != null && !checking && <Notice tone="warn">{check.failed ? t('updates.card.check_now_failed_message', { message: check.failed }) : t('updates.card.check_now_failed')}</Notice>}
      {s.checkNowError && (
        <Notice tone="bad" onClose={clearCheckNowError}>
          {s.checkNowBlockedBy.length > 0 ? t('updates.card.check_now_blocked', { reasons: blockedText(s.checkNowBlockedBy) }) : t('updates.card.check_now_error', { error: s.checkNowError })}
        </Notice>
      )}
    </div>
  )
}

function UpdateProgress({ update, recoveryRequired }: { update: VoUpdateView; recoveryRequired: boolean }) {
  return (
    <JobView id={update.id} failed={update.state === 'failed'} log={update.log} show={t('updates.progress.show_log')} hide={t('updates.progress.hide_log')}>
      {update.state === 'running' ? (
        <RunningBox title={t(`updates.progress.running.${update.kind}`)}>
          <div className="task run -mx-1 [overflow-wrap:anywhere]">
            <span className="ic">
              <LoaderCircle size={15} className="spin" />
            </span>
            <span className="shimmer">{update.stepLabel || t('updates.progress.starting')}</span>
            <span />
          </div>
          {update.resumed && <div className="text-[12px] text-ink-3">{t('updates.progress.resumed')}</div>}
          <div className="font-medium text-warn">{t('updates.dont_power_off')}</div>
        </RunningBox>
      ) : (
        <Notice tone={update.state === 'succeeded' ? 'good' : update.state === 'interrupted' ? 'warn' : 'bad'} onClose={() => dismissUpdate(update.id)}>
          <div>
            <b>{update.state === 'failed' && update.firmware ? t('updates.progress.firmware_failed') : t(`updates.progress.result.${update.state}.${update.kind}`)}</b>
            {update.finishedAt && <span className="text-[12px] text-ink-2"> · {fmtDateTime(update.finishedAt)}</span>}
          </div>
          {update.stepLabel && <div className="text-ink-2">{t('updates.progress.stopped_at', { step: update.stepLabel })}</div>}
          {update.message && <div className="text-ink-2">{update.message}</div>}
          {update.state === 'interrupted' && <div className="text-ink-2">{t('updates.progress.finish_hint')}</div>}
          {update.canContinue && !recoveryRequired && <div className="text-ink-2">{t('updates.progress.continue_hint')}</div>}
        </Notice>
      )}
    </JobView>
  )
}

/** A line under a version, across the row. */
const KVNote = ({ children }: { children: string }) => <span className="col-span-2 -mt-1 text-right text-[12px] text-ink-3">{children}</span>

// The report the installer leaves in Klipper's log folder for a board it can't support yet, as the printer warnings
// name it (installer/runtime/board_firmware.py).
const boardReportFile = (id: string) =>
  id === 'thr' ? 'vo_thr_firmware.json' : id === 'mcu' ? 'vo_mainboard_firmware.json' : `vo_box_firmware_${id}.json`

/** What reporting a board Valve Oil can't support yet takes: the prefilled issue, what the form still asks, and the report. */
function BoardSupport({ board, url }: { board: VoBoardView; url: string }) {
  const report = boardReportFile(board.id)
  return (
    <div className="tone-warn mt-2 grid gap-1.5 rounded-xl px-3 py-2.5">
      <b className="text-ink">{t('updates.boards.support.title', { name: board.name })}</b>
      <ol className="list-decimal grid gap-0.5 pl-5 text-ink-2">
        <li>{t('updates.boards.support.step_open', { name: board.name })}</li>
        <li>{t('updates.boards.support.step_origin', { name: board.name })}</li>
        <li>{t('updates.boards.support.step_report')}</li>
      </ol>
      <div className="flex flex-wrap gap-2">
        <a className="btn btn-sm" href={url} target="_blank" rel="noopener noreferrer">
          {t('updates.boards.support.open')} <ExternalLink size={13} />
        </a>
        <a className="btn btn-sm btn-ghost" href={client.fileUrl('logs', report)} download={report}>
          <Download size={13} /> {t('updates.boards.support.download')}
        </a>
      </div>
    </div>
  )
}

function BoardsCard({ view }: { view: VoStatusView }) {
  if (view.boards.length === 0) return null
  return (
    <Card title={t('updates.boards.title')} icon={<Cpu size={14} />}>
      <div className="grid grid-cols-1">
        {view.boards.map((board, i) => {
          const explanation = boardExplanation(board)
          return (
            <div key={board.id} className={`py-2.5 ${i > 0 ? 'border-t border-line' : 'pt-0'}`}>
              <div className="flex flex-wrap items-start gap-3">
                <div className="min-w-0 flex-1">
                  <div className="font-medium">{board.name}</div>
                  <div className="text-[12.5px] text-ink-3">{boardFirmwareText(board)}</div>
                </div>
                <span className={`pill ${BOARD_TONE[board.badge]} max-w-full flex-none pill-sm whitespace-normal`}>{t(`updates.boards.badge.${board.badge}`)}</span>
              </div>
              {(explanation || board.shownDetail) && (
                <div className="mt-1.5 text-ink-2">
                  {explanation}
                  {board.shownDetail && <div className={`[overflow-wrap:anywhere] ${explanation ? 'mt-0.5 text-[12px] text-ink-3' : ''}`}>{board.shownDetail}</div>}
                </div>
              )}
              {board.reportUrl && (board.state === 'unrecognized_bootloader' || board.state === 'unrecognized_firmware') ? (
                <BoardSupport board={board} url={board.reportUrl} />
              ) : board.reportUrl && (
                <a className="btn btn-sm mt-2" href={board.reportUrl} target="_blank" rel="noopener noreferrer">
                  {t('updates.boards.report')} <ExternalLink size={13} />
                </a>
              )}
            </div>
          )
        })}
      </div>
    </Card>
  )
}
