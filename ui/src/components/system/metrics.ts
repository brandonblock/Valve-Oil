import { createStore, useStore } from '../../lib/store'
import { klipperCpuTime, printer, type HostStats, type Status } from '../../state/printer'
import { onPageShown, pageHidden } from '../visibility'
import { createBuffer, klipperChartValues, mcuChartValues, pushSample, round2, type SeriesBuffer } from './chart-data'

// Rolling buffers behind the System screen's charts, sampled once a second from the printer state whether or not the
// screen is open, so the charts already have history when it's opened (as Fluidd's do).

/** Seconds of history the system charts keep, as Fluidd's CHART_SYSTEM_RETENTION. */
export const SYSTEM_RETENTION = 600

export type SystemBuffers = { host: SeriesBuffer; klipper: SeriesBuffer; mcus: Record<string, SeriesBuffer> }
const buffers: SystemBuffers = { host: createBuffer(), klipper: createBuffer(), mcus: {} }

const rev = createStore(0)
/** Re-renders once a second with the buffers (mutated in place). */
export function useSystemBuffers(): SystemBuffers {
  useStore(rev, (r) => r)
  return buffers
}

function hostValues(host: HostStats | null, stats: Status[string] | undefined): Record<string, number> {
  const out: Record<string, number> = {}
  if (host?.cpu != null) out.cpu = round2(host.cpu)
  if (host?.cpuTemp != null) out.cpu_temp = round2(host.cpuTemp)
  if (host?.moonrakerCpu != null) out.moonraker = round2(host.moonrakerCpu)
  if (host?.memory?.total) out.memused = round2(((host.memory.total - host.memory.available) / host.memory.total) * 100)
  else if (typeof stats?.memavail === 'number' && totalMemoryKb) out.memused = round2(((totalMemoryKb - stats.memavail) / totalMemoryKb) * 100)
  return out
}

/** machine.system_info's total memory, for memory use when Moonraker hasn't sent its own figures yet. */
let totalMemoryKb = 0
export function setTotalMemory(kb: number | undefined) {
  if (kb) totalMemoryKb = kb
}

let lastCpu: ReturnType<typeof klipperCpuTime> = null
function sample() {
  const s = printer.get()
  if (s.conn !== 'open') return
  const now = Date.now()
  const host = hostValues(s.host, s.status.system_stats)
  if (Object.keys(host).length) pushSample(buffers.host, now, host, SYSTEM_RETENTION)
  if (s.klippy === 'ready') {
    const cpu = klipperCpuTime()
    pushSample(buffers.klipper, now, klipperChartValues(s.status.system_stats, lastCpu, cpu, s.status.vo_klipper_health), SYSTEM_RETENTION)
    lastCpu = cpu
    for (const name of s.objects) {
      if (name !== 'mcu' && !name.startsWith('mcu ')) continue
      const v = mcuChartValues(s.status[name]?.last_stats)
      if (!Object.keys(v).length) continue
      pushSample((buffers.mcus[name] ??= createBuffer()), now, v, SYSTEM_RETENTION)
    }
  } else lastCpu = null
  // Charts aren't redrawn while the page is hidden; they catch up when it's shown.
  if (!pageHidden()) rev.set((r) => r + 1)
}

if (typeof window !== 'undefined') {
  setInterval(sample, 1000)
  onPageShown(() => rev.set((r) => r + 1))
}
