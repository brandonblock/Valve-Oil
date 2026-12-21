import { useEffect, useMemo, useState } from 'react'
import { CalendarClock, Clock, Layers, Play, Trash2 } from 'lucide-react'
import { Dialog, HoldButton, Notice, Segmented, Toggle } from './ui'
import { attempt, toast } from './toast'
import { Spool } from './Spool'
import { client, runGcode, usePrinter } from '../state/printer'
import { PRINT_CHOICE_CLEAR, polarCoolerOffered, printChoiceCommand, printChoiceDefaults, type PrintChoice } from '../state/print-choice'
import { deleteItem, fetchMeta, thumbnailUrl, type FileMeta } from '../state/files'
import { useBox, QIDI_BOX_EXTERNAL_SLOT } from '../state/box'
import { chooseSource, externalChosen, sourceCommands, sourceSlots, sourcesOk, type PrintSources } from '../state/print-sources'
import { PRINT_SCHEDULE_OBJECT, dateInputValue, defaultScheduleAt, printScheduleCommand, scheduleAt, scheduleAtOk, scheduleDateRange, timeInputValue } from '../state/print-schedule'
import { matchQidiBoxSlots, qidiBoxFileTools, qidiBoxSlotsForTool, normalizeQidiColor, qidiTextColor, type QidiBoxFileMetadata } from '../qidi/qidi-box'
import { displayName, fmtSize, fmtDuration, fmtAgo, fmtDayTime } from '../lib/format'
import { useTicking } from '../lib/browser'
import { useBedDryHome, useJobActive, usePrintSchedule } from '../state/job'
import { t } from '../i18n'
import { isRecord } from '../lib/json'

// Upstream Moonraker reports filament_type as one ';'-separated string; the Box matcher wants one entry per filament.
function boxMetadata(meta: FileMeta): QidiBoxFileMetadata {
  const split = (v: unknown) => (typeof v === 'string' ? v.split(';').map((x) => x.trim()) : Array.isArray(v) ? v.map(String) : undefined)
  return { ...(meta as QidiBoxFileMetadata), filament_type: split(meta.filament_type) }
}

// Files already rescanned for the filaments they use, so a file Moonraker still can't read is rescanned once.
const rescanned = new Set<string>()

/**
 * File details and Start print. With a QIDI Box connected and on, each filament in the file is matched to a loaded slot
 * first, or the external spool prints every filament for this print. With the Box off, every filament prints from the
 * external spool. Later schedules the print, with the same choices, for a date and time up to 7 days ahead.
 */
const NO_VARIABLES: Record<string, unknown> = {}

export function PrintDialog({ filename, onClose }: { filename: string; onClose: () => void }) {
  const [meta, setMeta] = useState<FileMeta | null>(null)
  const box = useBox()
  // Whether a print runs, and its file, rather than the whole job, whose numbers change with every status.
  const busy = useJobActive()
  // Klipper refuses print starts while filament dries on the bed.
  const { printStart } = useBedDryHome()
  const jobFile = usePrinter((s) => (s.status.print_stats?.filename ?? '') as string)
  const hasBox = box.boxCount > 0
  const [mapping, setMapping] = useState<PrintSources>({})
  const [starting, setStarting] = useState(false)
  const variables = usePrinter((s) => {
    const v = s.status.save_variables?.variables
    return isRecord(v) ? v : NO_VARIABLES
  })
  const objects = usePrinter((s) => s.objects)
  const profiles = usePrinter((s) => Object.keys(s.status.bed_mesh?.profiles ?? {}))
  const offered = polarCoolerOffered(objects, variables)
  const defaults = printChoiceDefaults(variables, offered)
  // The operator's changes; anything not changed follows the printer's settings as they are when the print starts.
  const [changes, setChanges] = useState<Partial<PrintChoice>>({})
  const chosen: PrintChoice = { ...defaults, ...changes }
  // Later is offered where Start is, on a printer with vo_print_schedule, and not while a print runs or is paused.
  const scheduleOffered = usePrinter((s) => s.objects.includes(PRINT_SCHEDULE_OBJECT)) && printStart && !busy
  const [when, setWhen] = useState<'now' | 'later'>('now')
  const [day, setDay] = useState('')
  const [time, setTime] = useState('')
  const later = scheduleOffered && when === 'later'
  const scheduled = usePrintSchedule()
  // A time that passes while the dialog is open turns Schedule off.
  useTicking(later, 15_000)
  const atMs = later ? scheduleAt(day, time) : null
  const nowMs = Date.now()
  const atOk = scheduleAtOk(atMs, nowMs)
  const chooseWhen = (next: 'now' | 'later') => {
    if (next === 'later' && !day) {
      const at = defaultScheduleAt(Date.now())
      setDay(dateInputValue(at))
      setTime(timeInputValue(at))
    }
    setWhen(next)
  }

  useEffect(() => {
    let live = true
    fetchMeta(filename, true).then(async (m) => {
      if (!live) return
      setMeta(m)
      // Older metadata may not name the tools a file uses; rescan once so QIDI's Moonraker fills them in.
      if (hasBox && m && !qidiBoxFileTools(boxMetadata(m)).named && !rescanned.has(filename)) {
        rescanned.add(filename)
        try {
          const r = await client.call<FileMeta>('server.files.metascan', { filename })
          if (live && r) setMeta(r)
        } catch {}
      }
    })
    return () => {
      live = false
    }
    // Read once per file. Whether a Box is connected only decides the rescan, and a Box connecting later reads nothing again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filename])

  const fileTools = useMemo(() => (meta ? qidiBoxFileTools(boxMetadata(meta)) : null), [meta])
  // Match once per file; the user's picks win after that.
  const [matchedTools, setMatchedTools] = useState<typeof fileTools>(null)
  if (fileTools !== matchedTools) {
    setMatchedTools(fileTools)
    if (fileTools && hasBox) setMapping(matchQidiBoxSlots(fileTools.tools, box.slots))
  }

  const useBoxForPrint = box.enabled
  const sources = { hasBox, enabled: useBoxForPrint, fileTools, sources: mapping }
  const mappingOk = sourcesOk(sources)
  // The external spool prints every filament: chosen for this print, or the Box is off.
  const external = !useBoxForPrint || (fileTools != null && externalChosen(fileTools.tools, mapping))

  const start = async () => {
    setStarting(true)
    try {
      // The Box's sources and the print's choices go in one script, which stops at the first line that fails.
      const choice = printChoiceCommand(filename, chosen, defaults)
      const lines = [...sourceCommands(sources), ...(choice ? [choice] : [])]
      if (lines.length) await runGcode(lines.join('\n'))
      try {
        await client.print('start', { filename })
      } catch (e) {
        if (choice) void runGcode(PRINT_CHOICE_CLEAR).catch(() => {})
        throw e
      }
      toast(t('app.print.started', { name: displayName(filename) }))
      location.hash = '#/home'
      onClose()
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), 'error')
    }
    setStarting(false)
  }

  // One line, with the Box's sources and the print's choices, which the printer sends itself at the time.
  const schedule = async () => {
    if (!scheduleAtOk(atMs, Date.now())) return
    setStarting(true)
    try {
      await runGcode(printScheduleCommand(filename, atMs, sourceSlots(sources), chosen, defaults))
      toast(t('app.print.scheduled', { file: displayName(filename), time: fmtDayTime(atMs / 1000) }))
      location.hash = '#/home'
      onClose()
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), 'error')
    }
    setStarting(false)
  }

  // The file leaves the lists at once; it comes back, with the error, if Moonraker can't delete it.
  const remove = () => {
    onClose()
    void attempt(() => deleteItem('gcodes', { kind: 'file', path: filename, modified: meta?.modified }))
  }

  const thumb = thumbnailUrl(filename, meta, 200)
  return (
    <Dialog
      open
      onClose={onClose}
      title={<span className="block truncate">{displayName(filename)}</span>}
      footer={
        <>
          <HoldButton className="mr-auto" onHold={remove} disabled={busy && jobFile === filename}>
            <Trash2 size={14} /> {t('app.print.hold_delete')}
          </HoldButton>
          <button className="btn" onClick={onClose}>
            {t('common.close')}
          </button>
          {later ? (
            <button className="btn btn-primary" disabled={!mappingOk || starting || !meta || !atOk} onClick={schedule}>
              <CalendarClock size={14} /> {t('app.print.schedule')}
            </button>
          ) : (
            printStart && (
              <button className="btn btn-primary" disabled={busy || !mappingOk || starting || !meta} onClick={start}>
                <Play size={14} /> {t('app.print.start')}
              </button>
            )
          )}
        </>
      }
    >
      <div className="flex gap-4">
        <div className="grid h-[120px] w-[150px] flex-none place-items-center overflow-hidden rounded-xl well">
          {thumb ? <img src={thumb} alt="" className="max-h-full max-w-full object-contain" /> : <Layers size={28} className="text-ink-3" />}
        </div>
        <div className="grid min-w-0 content-start gap-1.5">
          <div className="flex flex-wrap gap-1.5">
            {meta?.estimated_time != null && (
              <span className="chip">
                <Clock size={12} /> {fmtDuration(meta.estimated_time)}
              </span>
            )}
            {meta?.layer_height != null && <span className="chip">{t('app.print.layers', { n: meta.layer_height })}</span>}
            {meta?.filament_weight_total != null && <span className="chip">{t('app.units.g', { n: Math.round(meta.filament_weight_total) })}</span>}
          </div>
          <div className="text-ink-3">
            {[meta?.slicer, meta?.size != null ? fmtSize(meta.size) : null, meta?.modified ? t('app.print.modified', { ago: fmtAgo(meta.modified) }) : null].filter(Boolean).join(' · ')}
          </div>
          {busy && <div className="text-warn">{t('app.print.busy')}</div>}
          {!printStart && <div className="text-warn">{t('app.print.drying')}</div>}
        </div>
      </div>

      {scheduleOffered && (
        <div className="mt-4 grid gap-2.5 rounded-xl well px-3.5 py-2.5">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            <div className="min-w-0 flex-1 font-semibold">{t('app.print.start_when')}</div>
            <Segmented
              value={when}
              label={t('app.print.start_when')}
              onChange={chooseWhen}
              options={[
                { value: 'now', label: t('app.print.now') },
                { value: 'later', label: t('app.print.later') },
              ]}
            />
          </div>
          {later && (
            <>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                <div className="min-w-0 flex-1 font-semibold">{t('app.print.date')}</div>
                <input type="date" className="field" aria-label={t('app.print.date')} required {...scheduleDateRange(nowMs)} value={day} onChange={(e) => setDay(e.target.value)} />
              </div>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                <div className="min-w-0 flex-1 font-semibold">{t('app.print.time')}</div>
                <input type="time" className="field" aria-label={t('app.print.time')} required value={time} onChange={(e) => setTime(e.target.value)} />
              </div>
              {scheduled && <div className="text-[12.5px] text-ink-3">{t('app.print.replaces', { file: displayName(scheduled.file), time: fmtDayTime(scheduled.at) })}</div>}
            </>
          )}
        </div>
      )}

      <PrintOptions
        chosen={chosen}
        profiles={profiles}
        offered={offered}
        onMesh={(mesh) => setChanges((c) => ({ ...c, mesh }))}
        onPolarCooler={(polarCooler) => setChanges((c) => ({ ...c, polarCooler }))}
      />

      {hasBox && fileTools && (
        <div className="mt-4 grid gap-3">
          {!useBoxForPrint && <div className="text-ink-2">{t('app.print.box_off')}</div>}
          {useBoxForPrint && fileTools.tools.length > 0 && <div className="text-ink-2">{t('app.print.choose_slots')}</div>}
          {useBoxForPrint && !fileTools.named && !external && <div className="text-ink-2">{t('app.print.unnamed')}</div>}
          {fileTools.tools.map((tool) => {
            const options = qidiBoxSlotsForTool(tool, box.slots)
            const color = normalizeQidiColor(tool.color)
            const pick = (slot: number) => setMapping((m) => chooseSource(fileTools.tools, box.slots, m, tool.tool, slot))
            const on = (slot: number) => mapping[tool.tool] === slot
            return (
              <div key={tool.tool} className="grid gap-2 rounded-xl px-3.5 py-2.5 shadow-[inset_0_0_0_1px_var(--line)]">
                <div className="flex items-center gap-2.5">
                  <span className="inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-[12.5px] font-bold" style={{ background: color ?? 'var(--inset)', color: qidiTextColor(color), boxShadow: 'inset 0 0 0 1px rgb(128 128 128 / 0.4)' }}>
                    T{tool.tool} · {tool.type || '?'}
                  </span>
                  <span className="flex-1" />
                  {!useBoxForPrint && <span className="text-ink-3">{t('app.print.external_spool')}</span>}
                </div>
                {useBoxForPrint && (
                  <>
                    <div className="flex flex-wrap gap-1.5">
                      {options.map((s) => (
                        <button key={s.index} type="button" className={`choice pl-1.5! ${on(s.index) ? 'on' : ''}`} aria-pressed={on(s.index)} onClick={() => pick(s.index)} title={[s.vendor, s.name].filter(Boolean).join(' ')}>
                          <Spool slot={s} size={20} label={false} />
                          {s.label}
                          <span className="font-medium text-ink-3">{s.name ?? s.type}</span>
                        </button>
                      ))}
                      <button type="button" className={`choice ${on(QIDI_BOX_EXTERNAL_SLOT) ? 'on' : ''}`} aria-pressed={on(QIDI_BOX_EXTERNAL_SLOT)} onClick={() => pick(QIDI_BOX_EXTERNAL_SLOT)}>
                        {t('app.print.external_spool')}
                      </button>
                    </div>
                    {!options.length && !external && <div className="text-[12.5px] text-ink-3">{tool.type ? t('app.print.none_of_type', { type: tool.type }) : t('app.print.none_matching')}</div>}
                  </>
                )}
              </div>
            )
          })}
          {useBoxForPrint && !mappingOk && <Notice tone="warn">{t('app.print.map_all')}</Notice>}
          {external && box.toolheadFilament === false && <Notice tone="warn">{t('app.print.no_toolhead_filament')}</Notice>}
          {useBoxForPrint && !external && box.slots.every((s) => s.index === QIDI_BOX_EXTERNAL_SLOT || !s.present) && <div className="text-ink-3">{t('app.print.no_slots')}</div>}
        </div>
      )}
    </Dialog>
  )
}

/** The bed mesh and, where one is attached, the polar cooler for this print only. */
function PrintOptions({ chosen, profiles, offered, onMesh, onPolarCooler }: { chosen: PrintChoice; profiles: string[]; offered: boolean; onMesh: (mesh: string) => void; onPolarCooler: (on: boolean) => void }) {
  const names = chosen.mesh && !profiles.includes(chosen.mesh) ? [...profiles, chosen.mesh] : profiles
  return (
    <div className="mt-4 grid gap-2.5 rounded-xl well px-3.5 py-2.5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <div className="min-w-0 flex-1 font-semibold">{t('app.print.mesh')}</div>
        <select className="field max-w-full" aria-label={t('app.print.mesh')} value={chosen.mesh} onChange={(e) => onMesh(e.target.value)}>
          <option value="">{t('app.print.mesh_fresh')}</option>
          {names.map((name) => (
            <option key={name} value={name}>
              {profiles.includes(name) ? t('app.print.mesh_load', { name }) : t('app.print.mesh_missing', { name })}
            </option>
          ))}
        </select>
      </div>
      {offered && chosen.polarCooler != null && (
        <div className="flex items-center gap-3">
          <div className="min-w-0 flex-1 font-semibold">{t('app.print.polar_cooler')}</div>
          <Toggle checked={chosen.polarCooler} label={t('app.print.polar_cooler')} onChange={onPolarCooler} />
        </div>
      )}
      <div className="text-[12.5px] text-ink-3">{t('app.print.options_sub')}</div>
    </div>
  )
}
