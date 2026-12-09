import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles.css'
import { App } from './App'
import { startPrinterConnection } from './state/printer'
import { startUpdateCheck } from './lib/update-check'
import { startValveOilStatus } from './state/valve-oil'
import { startPrinterClock } from './state/printer-clock'
import { clockStore, initLanguage, languageStore } from './i18n'
import { useStore } from './lib/store'

startPrinterConnection()
startUpdateCheck()
startValveOilStatus()
startPrinterClock()

/**
 * Remounts the app when the language or the printer's clock changes, so every message and time is made again. Printer state lives in
 * stores.
 */
function Root() {
  const lang = useStore(languageStore, (s) => s.lang)
  const clock = useStore(clockStore, (s) => s)
  return <App key={`${lang} ${clock}`} />
}

void initLanguage().then(() =>
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <Root />
    </StrictMode>,
  ),
)
