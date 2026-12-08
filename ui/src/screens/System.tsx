import { useEffect } from 'react'
import { PageHeader, Segmented } from '../components/ui'
import { href, useSubPath } from '../lib/router'
import { useLoadSystemInfo } from '../components/system/system-info'
import { Overview } from '../components/system/Overview'
import { Services } from '../components/system/Services'
import { Logs } from '../components/system/Logs'
import { setScreenPopped } from '../components/system/screen-window'
import { Diagnostics } from '../components/system/Diagnostics'
import { openPopOut } from '../components/ssh-console/launcher'
import { t, type MessageKey } from '../i18n'

const TABS = ['overview', 'services', 'logs', 'diagnostics'] as const
type Tab = (typeof TABS)[number]

export function SystemScreen() {
  const [sub] = useSubPath()
  const tab: Tab = TABS.some((v) => v === sub) ? (sub as Tab) : 'overview'
  useLoadSystemInfo()
  // The Printer screen and the SSH console were tabs here; a link to one opens its window.
  useEffect(() => {
    if (sub === 'screen') setScreenPopped(true)
    if (sub === 'ssh') openPopOut()
  }, [sub])
  return (
    <div className="grid min-w-0 grid-cols-1 gap-3.5">
      <PageHeader title={t('system.title')}>
        <Segmented value={tab} label={t('system.title')} options={TABS.map((v) => ({ value: v, label: t(`system.tabs.${v}` as MessageKey), href: v === 'overview' ? href('system') : href('system', v) }))} />
      </PageHeader>
      {tab === 'overview' && <Overview />}
      {tab === 'services' && <Services />}
      {tab === 'logs' && <Logs />}
      {tab === 'diagnostics' && <Diagnostics />}
    </div>
  )
}
