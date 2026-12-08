// Valve Oil's list of printer commands for the SSH console: what autocomplete suggests and what the quick commands run.
// Each has a description in system.ssh.commands.<id>. Commands that restart or stop Klipper or the printer stop a
// print, so they are tagged and ask first while one runs. The text is what an operator would type over SSH on any of
// the printers, as `qidi`.

export type CommandGroup = 'logs' | 'services' | 'system' | 'network' | 'files'

export type ConsoleCommand = { id: string; command: string; group: CommandGroup; stopsPrint?: boolean }

/* i18n-ignore-start: shell commands, the same in every language */
export const COMMANDS: ConsoleCommand[] = [
  { id: 'klippy_follow', command: 'tail -f ~/printer_data/logs/klippy.log', group: 'logs' },
  { id: 'klippy_tail', command: 'tail -n 200 ~/printer_data/logs/klippy.log', group: 'logs' },
  { id: 'moonraker_log', command: 'tail -n 200 ~/printer_data/logs/moonraker.log', group: 'logs' },
  { id: 'logs_folder', command: 'ls -lh ~/printer_data/logs', group: 'logs' },
  { id: 'kernel', command: 'sudo dmesg -T | tail -n 50', group: 'logs' },
  { id: 'journal_klipper', command: 'journalctl -u klipper -n 50 --no-pager', group: 'logs' },
  { id: 'journal_moonraker', command: 'journalctl -u moonraker -n 50 --no-pager', group: 'logs' },
  { id: 'journal_vo_status', command: 'journalctl -u vo-status -n 50 --no-pager', group: 'logs' },
  { id: 'journal_vo_screen', command: 'journalctl -u vo-screen -n 50 --no-pager', group: 'logs' },
  { id: 'journal_vo_box_monitor', command: 'journalctl -u vo-box-monitor -n 50 --no-pager', group: 'logs' },
  { id: 'journal_vo_qidi_agent', command: 'journalctl -u vo-qidi-agent -n 50 --no-pager', group: 'logs' },
  { id: 'status_services', command: 'systemctl status klipper moonraker --no-pager', group: 'services' },
  { id: 'failed', command: 'systemctl --failed --no-pager', group: 'services' },
  { id: 'restart_klipper', command: 'sudo systemctl restart klipper', group: 'services', stopsPrint: true },
  { id: 'restart_moonraker', command: 'sudo systemctl restart moonraker', group: 'services' },
  { id: 'restart_nginx', command: 'sudo systemctl restart nginx', group: 'services' },
  { id: 'restart_qidi_client', command: 'sudo systemctl restart qidi-client', group: 'services' },
  { id: 'restart_vo_status', command: 'sudo systemctl restart vo-status', group: 'services' },
  { id: 'restart_vo_screen', command: 'sudo systemctl restart vo-screen', group: 'services' },
  { id: 'restart_vo_remote_screen', command: 'sudo systemctl restart vo-remote-screen', group: 'services' },
  { id: 'restart_vo_addons', command: 'sudo systemctl restart vo-addons', group: 'services' },
  { id: 'reboot', command: 'sudo reboot', group: 'system', stopsPrint: true },
  { id: 'disk', command: 'df -h', group: 'system' },
  { id: 'memory', command: 'free -h', group: 'system' },
  { id: 'top', command: 'top -b -n 1 | head -20', group: 'system' },
  { id: 'uptime', command: 'uptime', group: 'system' },
  { id: 'usb', command: 'lsusb', group: 'system' },
  { id: 'serial', command: 'ls -l /dev/serial/by-id/', group: 'system' },
  { id: 'network', command: 'ip -brief address', group: 'network' },
  { id: 'ping', command: 'ping -c 4 1.1.1.1', group: 'network' },
  { id: 'config', command: 'cd ~/printer_data/config && ls -l', group: 'files' },
  { id: 'printer_cfg', command: 'less ~/printer_data/config/printer.cfg', group: 'files' },
]
/* i18n-ignore-end */

/** The quick commands Valve Oil supplies, in the row under the terminal; each is named in system.ssh.quick.<id>. */
export const QUICK_COMMANDS = ['klippy_follow', 'moonraker_log', 'status_services', 'disk', 'memory', 'top', 'network', 'config'] as const

export const commandById = (id: string) => COMMANDS.find((c) => c.id === id)

// systemctl or service restarting, stopping, or killing Klipper; the system rebooting, powering off, or halting.
const STOPS_PRINT = [
  /\b(systemctl|service)\b[^;&|\n]*\b(restart|stop|kill|try-restart|reload-or-restart)\b[^;&|\n]*\bklipper\b/,
  /\bservice\s+klipper\s+(restart|stop)\b/,
  /\bsystemctl\s+(reboot|poweroff|halt|kexec)\b/,
  /(^|[;&|(]\s*|\bsudo\s+(-\S+\s+)*)(reboot|poweroff|shutdown|halt)\b/,
]

/** Whether a command line restarts or stops Klipper or the printer, which stops a print. */
export function stopsPrint(line: string): boolean {
  const text = line.trim()
  return STOPS_PRINT.some((re) => re.test(text))
}
