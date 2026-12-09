// Klipper and Moonraker report "?" when they can read neither git nor a .version file, as QIDI ships them.
const reported = (v?: string) => (v && v !== '?' ? v : undefined)

// Valve Oil's Klipper's tree (installer/runtime/klipper_tree.py TREE_ROOT).
const VALVE_OIL_KLIPPER = '/home/qidi/vo-klipper'

/** Klipper's version from printer.info, or 'qidi' for QIDI's Klipper, which reports none. */
export function klipperVersion(info: { software_version?: string; klipper_path?: string }): string | undefined {
  const version = reported(info.software_version)
  if (version) return version
  const path = info.klipper_path
  if (!path) return undefined
  return path === VALVE_OIL_KLIPPER || path.startsWith(`${VALVE_OIL_KLIPPER}/`) ? undefined : 'qidi'
}

/** Moonraker's version from server.info: its API's version when it reports none. */
export function moonrakerVersion(info: { moonraker_version?: string; api_version_string?: string }): string | undefined {
  return reported(info.moonraker_version) ?? (info.api_version_string ? `API ${info.api_version_string}` : undefined)
}
