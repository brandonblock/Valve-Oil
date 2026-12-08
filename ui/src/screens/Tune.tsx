import { useEffect } from 'react'
import { PageHeader, Segmented } from '../components/ui'
import { href, useSubPath } from '../lib/router'
import { registerObjects, usePrinter } from '../state/printer'
import { BedMeshTab } from '../components/tune/BedMeshTab'
import { BedSoakTab } from '../components/tune/BedSoakTab'
import { CalibrateTab } from '../components/tune/CalibrateTab'
import { MotionPanel } from '../components/tune/motion/MotionPanel'
import { meshPreview } from '../components/tune/mesh'
import { t } from '../i18n'

// Klipper's BED_SCREWS_ADJUST helper isn't in the app's default subscription.
registerObjects((name) => name === 'bed_screws')

type Tab = 'mesh' | 'soak' | 'calibrate' | 'motion'

export function TuneScreen() {
  const sub = useSubPath()[0]
  const hasMesh = usePrinter((s) => 'bed_mesh' in s.status)
  const hasSoak = usePrinter((s) => 'vo_bed_soak' in s.status)
  const hasMotion = usePrinter((s) => !!s.settings.resonance_tester)
  const tab: Tab = sub === 'motion' && hasMotion ? 'motion' : sub === 'soak' && hasSoak ? 'soak' : sub === 'calibrate' || !hasMesh ? 'calibrate' : 'mesh'

  // A bed soak mesh shown on the Bed mesh tab belongs to this screen.
  useEffect(() => () => meshPreview.set(null), [])

  return (
    <div className="grid min-w-0 grid-cols-1 gap-3.5">
      <PageHeader title={t('tune.screen.title')}>
        <Segmented
          label={t('tune.screen.title')}
          value={tab}
          options={[
            ...(hasMesh ? [{ value: 'mesh' as const, label: t('tune.screen.tab_mesh'), href: href('tune') }] : []),
            ...(hasSoak ? [{ value: 'soak' as const, label: t('tune.screen.tab_soak'), href: href('tune', 'soak') }] : []),
            { value: 'calibrate' as const, label: t('tune.screen.tab_calibrate'), href: href('tune', 'calibrate') },
            ...(hasMotion ? [{ value: 'motion' as const, label: t('motion.title'), href: href('tune', 'motion') }] : []),
          ]}
        />
      </PageHeader>
      {tab === 'mesh' && <BedMeshTab />}
      {tab === 'soak' && <BedSoakTab />}
      {tab === 'calibrate' && <CalibrateTab />}
      {tab === 'motion' && <MotionPanel />}
    </div>
  )
}
