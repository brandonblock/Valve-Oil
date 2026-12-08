#!/usr/bin/env bash
# Measure Valve Oil's services on a printer, each service's CPU over a window and its RSS, PSS, and swap at its end.
#
#   scripts/measure_vo_services.sh --host <printer-ip> [--user qidi] [--seconds 60]
#
# Reads /proc and the services' cgroups on the printer as root, through systemd-run, which QIDI's firmware lets the
# qidi user run without a password; it starts, stops, and changes nothing. Each service is the processes in its unit's
# cgroup, whether it runs from Python or from vo-services. The budget (the installer-lifecycle spec's "Valve Oil's
# services stay within a resource budget") is measured at idle, with Klipper ready, nothing printing, and no browser
# connected, which the header lines show.
set -euo pipefail

host=""
user="qidi"
seconds=60
while [ $# -gt 0 ]; do
  case "$1" in
    --host) host="$2"; shift 2 ;;
    --user) user="$2"; shift 2 ;;
    --seconds) seconds="$2"; shift 2 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
if [ -z "$host" ]; then
  echo "usage: $0 --host <printer-ip> [--user qidi] [--seconds 60]" >&2
  exit 2
fi
case "$seconds" in ''|*[!0-9]*) echo "--seconds takes a whole number" >&2; exit 2 ;; esac

# The sampler runs on the printer as root, from standard input.
read -r -d '' SAMPLER <<'SAMPLER' || true
set -eu
window="$1"
units="vo-qidi-block vo-remote-screen vo-qidi-agent vo-addons vo-status vo-ssh-console"
hz=$(getconf CLK_TCK)
pids() { cat "/sys/fs/cgroup/system.slice/$1.service/cgroup.procs" 2>/dev/null || true; }
ticks() {
  total=0
  for pid in $(pids "$1"); do
    stat=$(sed 's/^.*) //' "/proc/$pid/stat" 2>/dev/null) || continue
    set -- $stat
    total=$((total + ${12} + ${13}))
  done
  echo "$total"
}
field() { value=$(awk -v key="$2" '$1 == key {print $2; exit}' "$1" 2>/dev/null || true); echo "${value:-0}"; }
klipper=$(curl -s --max-time 3 'http://127.0.0.1:7125/printer/objects/query?print_stats=state&webhooks=state' || true)
echo "# $(hostname) $(date -u +%Y-%m-%dT%H:%M:%SZ) up $(cut -d' ' -f1 /proc/uptime)s, ${window}s window"
echo "# klipper: $(echo "$klipper" | tr -d ' \n' | sed -n 's/.*"webhooks":{"state":"\([a-z]*\)".*/\1/p'), print: $(echo "$klipper" | tr -d ' \n' | sed -n 's/.*"print_stats":{"state":"\([a-z]*\)".*/\1/p')"
echo "# websocket clients: $(ss -Htn state established '( sport = :7125 or sport = :80 )' 2>/dev/null | grep -vc 127.0.0.1 || true) remote TCP connections to Moonraker and nginx"
echo "# memory: $(field /proc/meminfo MemAvailable:) kB available of $(field /proc/meminfo MemTotal:) kB"
for unit in $units; do eval "start_$(echo "$unit" | tr - _)=$(ticks "$unit")"; done
sleep "$window"
printf '%-18s %-8s %7s %8s %8s %8s  %s\n' service runs_as cpu_% rss_kb pss_kb swap_kb command
total_cpu=0; total_rss=0; total_pss=0; total_swap=0
for unit in $units; do
  list=$(pids "$unit")
  if [ -z "$list" ]; then
    printf '%-18s %-8s\n' "$unit" "-"
    continue
  fi
  eval "start=\$start_$(echo "$unit" | tr - _)"
  end=$(ticks "$unit")
  cpu=$(awk -v d=$((end - start)) -v hz="$hz" -v w="$window" 'BEGIN {printf "%.2f", 100 * d / hz / w}')
  rss=0; pss=0; swap=0; command=""
  for pid in $list; do
    rss=$((rss + $(field "/proc/$pid/status" VmRSS:)))
    pss=$((pss + $(field "/proc/$pid/smaps_rollup" Pss:)))
    swap=$((swap + $(field "/proc/$pid/status" VmSwap:)))
    [ -n "$command" ] || command=$(tr '\0' ' ' < "/proc/$pid/cmdline" | cut -c1-90)
  done
  case "$command" in *vo-services*) runs="program" ;; *python*) runs="python" ;; *) runs="other" ;; esac
  printf '%-18s %-8s %7s %8s %8s %8s  %s\n' "$unit" "$runs" "$cpu" "$rss" "$pss" "$swap" "$command"
  total_cpu=$(awk -v a="$total_cpu" -v b="$cpu" 'BEGIN {printf "%.2f", a + b}')
  total_rss=$((total_rss + rss)); total_pss=$((total_pss + pss)); total_swap=$((total_swap + swap))
done
printf '%-18s %-8s %7s %8s %8s %8s\n' total "" "$total_cpu" "$total_rss" "$total_pss" "$total_swap"
SAMPLER

ssh -o BatchMode=yes "$user@$host" "systemd-run --quiet --wait --pipe --collect /bin/sh -s $seconds" <<<"$SAMPLER"
