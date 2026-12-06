import { Check, Circle, Loader2 } from 'lucide-react'
import { t } from '../../i18n'
import { qidiBoxSlotLabel } from '../../qidi/qidi-box'
import type { StartStage } from '../../state/start-stages'

function stageName(name: string): string {
  switch (name) {
    case 'heat_bed':
      return t('home.job.stage.heat_bed')
    case 'heat_chamber':
      return t('home.job.stage.heat_chamber')
    case 'homing':
      return t('home.job.stage.homing')
    case 'load':
      return t('home.job.stage.load')
    case 'clean_nozzle':
      return t('home.job.stage.clean_nozzle')
    case 'level':
      return t('home.job.stage.level')
    case 'home_z':
      return t('home.job.stage.home_z')
    case 'mesh':
      return t('home.job.stage.mesh')
    case 'heat_nozzle':
      return t('home.job.stage.heat_nozzle')
    case 'prime':
      return t('home.job.stage.prime')
    default:
      // A stage a newer Valve Oil reports, by its name.
      return name.replace(/_/g, ' ')
  }
}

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
