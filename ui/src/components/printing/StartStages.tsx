import { Check, Circle, Loader2 } from 'lucide-react'
import { t, type MessageKey } from '../../i18n'
import { qidiBoxSlotLabel } from '../../qidi/qidi-box'
import type { StartStage } from '../../state/start-stages'

const STAGES = ['heat_bed', 'heat_chamber', 'homing', 'load', 'clean_nozzle', 'level', 'home_z', 'mesh', 'measure_z', 'prime']
// A stage a newer Valve Oil reports shows by its name.
const stageName = (name: string) => (STAGES.includes(name) ? t(`home.job.stage.${name}` as MessageKey) : name.replace(/_/g, ' '))

function stageDetail({ detail, state }: StartStage): string | null {
  if (!detail) return null
  if (detail.kind === 'temp') return state === 'done' ? t('home.job.stage_temp', { temp: detail.temp }) : t('home.job.stage_to', { temp: detail.temp })
  if (detail.kind === 'slot') return qidiBoxSlotLabel(detail.slot)
  return detail.profile || t('home.job.stage_adaptive')
}

/** The print start's stages in order: those done ticked, the current one marked, the rest to come. */
export function StartStages({ stages }: { stages: StartStage[] }) {
  return (
    <ol className="grid gap-1" aria-label={t('home.job.stages')}>
      {stages.map((stage) => {
        const now = stage.state === 'now'
        const done = stage.state === 'done'
        const detail = stageDetail(stage)
        return (
          <li
            key={stage.name}
            aria-current={now ? 'step' : undefined}
            className={`flex min-w-0 items-center gap-2 rounded-lg px-2 ${now ? 'h-8 bg-accent-tint shadow-[inset_0_0_0_1.5px_var(--accent)]' : 'h-[26px]'}`}
          >
            <span className="grid w-4 flex-none place-items-center">
              {done ? <Check size={15} className="text-good" /> : now ? <Loader2 size={15} className="spin text-accent-ink" /> : <Circle size={13} className="text-ink-3" />}
            </span>
            <span className={`truncate text-[14px] ${now ? 'font-bold text-accent-ink' : done ? 'text-ink-2' : 'text-ink-3'}`}>{stageName(stage.name)}</span>
            {detail && <span className="num ml-auto truncate pl-2 text-[12.5px] text-ink-3" title={detail}>{detail}</span>}
          </li>
        )
      })}
    </ol>
  )
}
