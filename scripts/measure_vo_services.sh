#!/usr/bin/env bash
# Measure Valve Oil's services on a printer, each service's CPU over a window and its RSS, PSS, and swap at its end.
#
#   scripts/measure_vo_services.sh --host <printer-ip> [--user qidi] [--seconds 60]
#
# Reads /proc and the services' cgroups on the printer as root, through systemd-run, which QIDI's firmware lets the
# qidi user run without a password; it starts, stops, and changes nothing. A service's CPU (cpu_%) is what its unit's
# cgroup used, from cpu.stat, so the commands it starts and reaps within the window (busctl, systemctl, ip, Python
# helpers) count. own_% is what the service's own processes used, those running at both ends of the window, from
# /proc in clock ticks, and helpers_% is the rest, which reads a hundredth or so below zero from the ticks' rounding
# when nothing else ran. Each command a service starts through busctl or systemctl also costs D-Bus and systemd some
# CPU, which the last lines show for dbus.service and init.scope with everything else they did in the window. Memory
# is per process from /proc, since the printers' kernels have no memory cgroup controller. The budget (the
# installer-lifecycle spec's "Valve Oil's services stay within a resource budget") is measured at idle, with Klipper
# ready, nothing printing, and no browser connected, which the header lines show.
set -euo pipefail

host=""
user="qidi"
seconds=60
while [ $# -gt 0 ]; do
  case "$1" in
    --host) host="$2"; shift 2 ;;
    --user) user="$2"; shift 2 ;;
    --seconds) seconds="$2"; shift 2 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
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
# Where busctl's and systemctl's requests are answered.
shared="system.slice/dbus.service init.scope"
cg=/sys/fs/cgroup
hz=$(getconf CLK_TCK)
cgroup2=no
[ "$(stat -fc %T "$cg" 2>/dev/null)" = cgroup2fs ] && cgroup2=yes
key() { echo "$1" | tr -c 'a-z0-9\n' _; }
pids() { cat "$cg/system.slice/$1.service/cgroup.procs" 2>/dev/null || true; }
# Microseconds of CPU every process in a cgroup has used since the cgroup was made, empty when there is no cgroup.
usage() { awk '$1 == "usage_usec" {print $2; exit}' "$cg/$1/cpu.stat" 2>/dev/null || true; }
# pid:ticks of user and system time for each process in a unit's cgroup.
ticks() {
  for pid in $(pids "$1"); do
    stat=$(sed 's/^.*) //' "/proc/$pid/stat" 2>/dev/null) || continue
    set -- $stat
    printf '%s:%s ' "$pid" $((${12} + ${13}))
  done
}
# Ticks used in the window by the processes in both lists.
own_ticks() {
  awk -v a="$1" -v b="$2" 'BEGIN {
    n = split(a, s, " "); for (i = 1; i <= n; i++) { split(s[i], p, ":"); t[p[1]] = p[2] }
    n = split(b, e, " "); for (i = 1; i <= n; i++) { split(e[i], p, ":"); if (p[1] in t) d += p[2] - t[p[1]] }
    print d + 0 }'
}
percent() { awk -v d="$1" -v per="$2" -v w="$window" 'BEGIN {printf "%.2f", 100 * d / per / w}'; }
add() { awk -v a="$1" -v b="$2" 'BEGIN {printf "%.2f", a + b}'; }
field() { value=$(awk -v key="$2" '$1 == key {print $2; exit}' "$1" 2>/dev/null || true); echo "${value:-0}"; }
klipper=$(curl -s --max-time 3 'http://127.0.0.1:7125/printer/objects/query?print_stats=state&webhooks=state' || true)
echo "# $(hostname) $(date -u +%Y-%m-%dT%H:%M:%SZ) up $(cut -d' ' -f1 /proc/uptime)s, ${window}s window"
echo "# klipper: $(echo "$klipper" | tr -d ' \n' | sed -n 's/.*"webhooks":{"state":"\([a-z]*\)".*/\1/p'), print: $(echo "$klipper" | tr -d ' \n' | sed -n 's/.*"print_stats":{"state":"\([a-z]*\)".*/\1/p')"
echo "# websocket clients: $(ss -Htn state established '( sport = :7125 or sport = :80 )' 2>/dev/null | grep -vc 127.0.0.1 || true) remote TCP connections to Moonraker and nginx"
echo "# memory: $(field /proc/meminfo MemAvailable:) kB available of $(field /proc/meminfo MemTotal:) kB"
[ "$cgroup2" = yes ] || echo "# no unified cgroup hierarchy, so cpu_% is own_% alone and the commands services start aren't counted"
for unit in $units; do
  k=$(key "$unit")
  eval "cg0_$k=\"$(usage "system.slice/$unit.service")\" own0_$k=\"$(ticks "$unit")\""
done
for group in $shared; do eval "shared0_$(key "$group")=\"$(usage "$group")\""; done
sleep "$window"
printf '%-18s %-8s %7s %7s %9s %8s %8s %8s  %s\n' service runs_as cpu_% own_% helpers_% rss_kb pss_kb swap_kb command
total_cpu=0; total_own=0; total_helpers=0; total_rss=0; total_pss=0; total_swap=0; notes=""
for unit in $units; do
  k=$(key "$unit")
  eval "cg0=\$cg0_$k own0=\$own0_$k"
  cg1=$(usage "system.slice/$unit.service")
  list=$(pids "$unit")
  if [ -z "$list" ] && [ -z "$cg0" ]; then
    printf '%-18s %-8s\n' "$unit" "-"
    continue
  fi
  own=$(percent "$(own_ticks "$own0" "$(ticks "$unit")")" "$hz")
  if [ "$cgroup2" = no ]; then
    cpu=$own; helpers="-"
  elif [ -z "$cg1" ]; then
    # Its cgroup went away with its last process, and the CPU it used went with it.
    cpu="-"; helpers="-"; notes="$notes $unit stopped in the window, so its CPU is unknown."
  else
    if [ -z "$cg0" ]; then
      cg0=0; notes="$notes $unit started in the window."
    elif [ "$cg1" -lt "$cg0" ]; then
      cg0=0; notes="$notes $unit restarted in the window, so its CPU is from the restart on."
    fi
    cpu=$(percent $((cg1 - cg0)) 1000000)
    helpers=$(awk -v a="$cpu" -v b="$own" 'BEGIN {printf "%.2f", a - b}')
  fi
  rss=0; pss=0; swap=0; command=""
  for pid in $list; do
    rss=$((rss + $(field "/proc/$pid/status" VmRSS:)))
    pss=$((pss + $(field "/proc/$pid/smaps_rollup" Pss:)))
    swap=$((swap + $(field "/proc/$pid/status" VmSwap:)))
    [ -n "$command" ] || command=$(tr '\0' ' ' < "/proc/$pid/cmdline" | cut -c1-90)
  done
  case "$command" in *vo-services*) runs="program" ;; *python*) runs="python" ;; "") runs="-" ;; *) runs="other" ;; esac
  printf '%-18s %-8s %7s %7s %9s %8s %8s %8s  %s\n' "$unit" "$runs" "$cpu" "$own" "$helpers" "$rss" "$pss" "$swap" "$command"
  [ "$cpu" = "-" ] || total_cpu=$(add "$total_cpu" "$cpu")
  total_own=$(add "$total_own" "$own")
  [ "$helpers" = "-" ] || total_helpers=$(add "$total_helpers" "$helpers")
  total_rss=$((total_rss + rss)); total_pss=$((total_pss + pss)); total_swap=$((total_swap + swap))
done
printf '%-18s %-8s %7s %7s %9s %8s %8s %8s\n' total "" "$total_cpu" "$total_own" "$total_helpers" "$total_rss" "$total_pss" "$total_swap"
[ -z "$notes" ] || echo "#$notes"
if [ "$cgroup2" = yes ]; then
  echo "# shared with the rest of the system, over the same window:"
  for group in $shared; do
    eval "before=\$shared0_$(key "$group")"
    after=$(usage "$group")
    if [ -n "$before" ] && [ -n "$after" ] && [ "$after" -ge "$before" ]; then
      printf '#   %-24s %7s%%\n' "${group#system.slice/}" "$(percent $((after - before)) 1000000)"
    fi
  done
fi
SAMPLER

ssh -o BatchMode=yes "$user@$host" "systemd-run --quiet --wait --pipe --collect /bin/sh -s $seconds" <<<"$SAMPLER"
