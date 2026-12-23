// Write a filament to the RFID tag on a Box slot's spool (VO_BOX_RFID_WRITE), so the Box sets the slot from it
// whenever the spool is loaded.
import { useRef, useState, type ReactNode } from 'react'
import { CircleAlert, CircleCheck, Hand, LoaderCircle, RotateCcw } from 'lucide-react'
import { Choices, Dialog, Notice } from './ui'
import { Spool } from './Spool'
import { toast } from './toast'
import { boxCommands, tagSets, useTagFormat, type BoxState, type QidiBoxSlot, type TagFormat } from '../state/box'
import { printer, runGcode, usePrinter } from '../state/printer'
import { useNozzleFilaments } from '../state/filament-library'
import { FilamentPicker } from './box/FilamentPicker'
import { TagColors } from './box/TagColors'
import { colorLabel, inUseColors, libraryFilament, savedTagColors } from './box/filament-choices'
import { BoxScene } from './box/BoxScene'
import { t } from '../i18n'
import { tr } from '../i18n/rich'
import { errorText } from '../lib/browser'
import { record } from '../lib/json'

export type TagJob = {
  run: number
  running: boolean
  action?: string
  test?: boolean
  slot?: string
  seconds?: number
  elapsed?: number
  turn?: number
  turned?: number
  lost?: number
  filament?: string | null
  format?: TagFormat | null
  // refusal `openspool_tag`: the tag can't hold an OpenSpool record. reads_as: for an OpenSpool write, the library
  // filament the Box sets the slot to from the tag, null when none matches.
  result?: { written: boolean; verified: boolean; layout: string; reason?: string; refusal?: string; reads_as?: string | null } | null
  error?: string | null
}

/** This dialog's write among the printer's jobs: a later run than AFTER, an operator write. */
const ownJob = (job: TagJob | undefined, after: number) => (job && job.run > after && job.action === 'write' && !job.test ? job : undefined)

/** Why a tag wasn't written, in the operator's terms. */
function refusal(layout: string, reason?: string, code?: string) {
  if (code === 'openspool_tag') return t('box.tag.refusal_openspool')
  const brands: Record<string, string> = { anycubic: 'Anycubic', elegoo: 'Elegoo', creality: 'Creality', tigertag: 'TigerTag', opentag3d: 'OpenTag3D', snapmaker: 'Snapmaker' }
  if (brands[layout]) return t('box.tag.refusal_brand', { brand: brands[layout] })
  const known: Record<string, string> = { bambu: t('box.tag.refusal_bambu'), locked: t('box.tag.refusal_locked'), unsupported: t('box.tag.refusal_unsupported') }
  // Otherwise the printer's reason, in English.
  return known[layout] ?? (reason ? t('box.tag.refusal_reason', { reason }) : t('box.tag.refusal_unknown'))
}

const BOLD = { b: (x: ReactNode) => <b>{x}</b> }

export function TagWriteDialog({ box, slot, onClose }: { box: BoxState; slot: QidiBoxSlot; onClose: () => void }) {
  // Tags offer only what this printer's nozzle can print.
  const database = useNozzleFilaments()
  const variables = usePrinter((s) => record(s.status.save_variables?.variables))
  const job = usePrinter((s) => s.status.vo_box_rfid?.job as TagJob | undefined)

  // Start from the slot's own filament and colors.
  const savedId = slot.filamentId ?? String(variables[`filament_slot${slot.index}`] ?? '')
  const [savedColors] = useState(() => savedTagColors(variables[`color_slot${slot.index}`], slot.color))
  // An ID the library lacks, such as an earlier firmware's numeric one, starts on the first filament instead.
  const initial = libraryFilament(database, savedId)
  const [id, setId] = useState(initial?.id ?? database[0]?.id ?? '')
  const [colors, setColors] = useState<string[]>(savedColors.length ? savedColors.slice(0, 4) : ['#FFFFFF'])
  // The format starts on the last one written, from here or the VO screen, until one is picked.
  const [storedFormat, saveFormat] = useTagFormat()
  const [pickedFormat, setFormat] = useState<TagFormat | null>(null)
  const format = pickedFormat ?? storedFormat

  // The run this dialog started, and how it ended.
  const [phase, setPhase] = useState<'form' | 'running' | 'done' | 'failed'>('form')
  const [message, setMessage] = useState('')
  const startRun = useRef(0)
  const closed = useRef(false)
  const mine = ownJob(job, startRun.current)
  // The format of the write this dialog started.
  const written = useRef<TagFormat>('qidi')

  const filament = database.find((f) => f.id === id)
  // The Box turns a spool sitting on an empty slot's rollers; with filament fed, it's turned by hand.
  const slotName = `slot${slot.index}`
  const turns =
    !slot.present &&
    Number(variables[slotName]) === 0 &&
    variables.slot_sync !== slotName &&
    variables.last_load_slot !== slotName

  const write = async () => {
    if (!filament || box.busy || !box.canWriteTag) return
    startRun.current = job?.run ?? 0
    written.current = format
    setPhase('running')
    saveFormat(format).catch(() => {})
    try {
      await runGcode(boxCommands.writeTag(slot.index, filament.id, colors, format))
      setPhase('done')
      setMessage('')
      if (closed.current) {
        const result = ownJob(printer.get().status.vo_box_rfid?.job as TagJob | undefined, startRun.current)?.result
        const sets = tagSets(format, filament.name, result)
        toast(sets === null ? t('box.tag.written_no_match_toast', { slot: slot.label }) : t('box.tag.written_toast', { slot: slot.label, filament: sets }))
      }
    } catch (e) {
      setPhase('failed')
      setMessage(errorText(e))
      if (closed.current) toast(t('box.tag.failed_toast', { slot: slot.label }), 'error')
    }
  }
  const close = () => {
    closed.current = true
    onClose()
  }

  const preview = { label: slot.label, present: true, color: colors[0] ?? null, reading: phase === 'running' }
  const title = t('box.tag.title', { slot: slot.label })

  if (phase !== 'form') {
    const result = mine?.result
    const failure = phase === 'failed' ? (result && !result.written ? refusal(result.layout, result.reason, result.refusal) : result && !result.verified ? t('box.tag.not_verified') : null) : null
    const sets = tagSets(written.current, filament?.name ?? '', result)
    const notFound = phase === 'failed' && !result
    return (
      <Dialog
        open
        onClose={close}
        title={title}
        footer={
          phase === 'running' ? (
            <button className="btn" onClick={close}>{t('box.tag.hide')}</button>
          ) : phase === 'done' ? (
            <>
              <button className="btn" disabled={!filament || box.busy || !box.canWriteTag} onClick={write}>
                {t('box.tag.write_again')}
              </button>
              <button className="btn btn-primary" onClick={close}>
                {t('common.done')}
              </button>
            </>
          ) : (
            <>
              <button className="btn" onClick={close}>
                {t('common.close')}
              </button>
              <button className="btn btn-primary" onClick={() => setPhase('form')}>
                {t('common.try_again')}
              </button>
            </>
          )
        }
      >
        <div className="flex items-center gap-3.5">
          <Spool slot={preview} size={52} />
          <div className="min-w-0 flex-1">
            <div className="font-semibold">{filament?.name}</div>
            <ColorRow colors={colors} />
          </div>
        </div>
        {phase === 'running' && <Progress job={mine} turns={turns} />}
        {phase === 'done' && (
          <>
            <Notice tone="good" icon={<CircleCheck size={17} />} className="mt-4">
              {sets === null ? tr('box.tag.done_no_match', {}, BOLD) : tr('box.tag.done', { filament: sets }, BOLD)}
            </Notice>
            <p className="mt-2.5 text-[12.5px] text-ink-3">{t('box.tag.flip_hint')}</p>
          </>
        )}
        {phase === 'failed' && (
          <Notice tone="bad" icon={<CircleAlert size={17} />} className="mt-4">
            {notFound ? tr('box.tag.not_found', {}, BOLD) : failure ? tr('box.tag.not_written', { reason: failure }, BOLD) : message}
          </Notice>
        )}
      </Dialog>
    )
  }

  return (
    <Dialog
      open
      onClose={close}
      title={title}
      footer={
        <>
          <button className="btn" onClick={close}>
            {t('common.cancel')}
          </button>
          <button className="btn btn-primary" disabled={!filament || box.busy || !box.canWriteTag} onClick={write}>
            {t('box.tag.write')}
          </button>
        </>
      }
    >
      <div className="grid gap-3.5">
        <BoxScene slots={box.slots} slot={slot} colors={colors} />
        <div className="text-ink-2">{t('box.tag.intro')}</div>
        <FilamentPicker database={database} value={filament?.id ?? null} onChange={setId} />
        <div className="grid gap-1.5">
          <span className="section-label">{t('box.tag.format')}</span>
          <Choices
            value={format}
            onChange={setFormat}
            options={[
              { value: 'qidi', label: t('box.tag.format_qidi') },
              { value: 'openspool', label: t('box.tag.format_openspool') },
            ]}
          />
          {format === 'openspool' && <span className="text-[12.5px] text-ink-3">{t('box.tag.openspool_hint')}</span>}
        </div>
        <TagColors colors={colors} onChange={setColors} inUse={inUseColors(box.slots, slot.index)} />
        <div className="tone-muted flex items-start gap-2.5 rounded-lg px-3 py-2.5">
          {turns ? <RotateCcw size={16} className="mt-0.5 flex-none" /> : <Hand size={16} className="mt-0.5 flex-none" />}
          <span className="text-ink-2">{turns ? t('box.tag.turns_hint') : t('box.tag.hand_hint')}</span>
        </div>
      </div>
    </Dialog>
  )
}

function ColorRow({ colors }: { colors: string[] }) {
  return (
    <div className="mt-1 flex items-center gap-1">
      {colors.map((c, i) => (
        <span key={i} className="inline-block h-3.5 w-3.5 rounded-full" style={{ background: c, boxShadow: 'inset 0 0 0 1px oklch(0 0 0 / .25)' }} title={colorLabel(c)} />
      ))}
      <span className="ml-1 text-[12.5px] text-ink-3">{colors.map((c) => colorLabel(c)).join(' · ')}</span>
    </div>
  )
}

function Progress({ job, turns }: { job: TagJob | undefined; turns: boolean }) {
  const turn = Math.abs(job?.turn ?? 0)
  const pct = turn ? Math.min(1, (job?.turned ?? 0) / turn) : job?.seconds ? Math.min(1, (job.elapsed ?? 0) / job.seconds) : 0
  const left = job?.seconds != null ? Math.max(0, Math.round(job.seconds - (job.elapsed ?? 0))) : null
  return (
    <div className="mt-4 grid gap-2">
      <div className="flex items-center gap-2">
        <LoaderCircle size={15} className="spin flex-none" />
        <span className="shimmer">{turns ? t('box.tag.turning') : t('box.tag.by_hand')}</span>
        <span className="num ml-auto text-ink-3">{turns ? t('box.tag.turned', { turned: Math.round(job?.turned ?? 0), total: turn || '—' }) : left != null ? t('box.tag.left', { s: left }) : ''}</span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-inset">
        <div className="h-full rounded-full bg-accent transition-[width] duration-300" style={{ width: `${pct * 100}%` }} />
      </div>
      {(job?.lost ?? 0) > 0 && <div className="text-[12.5px] text-ink-3">{t('box.tag.lost')}</div>}
    </div>
  )
}
