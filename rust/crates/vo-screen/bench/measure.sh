#!/bin/sh
# Measures the VO screen against its budget on a printer that isn't printing: CPU idle and with a print's status
# stream (print_relay.py), memory, time to the first frame, and tap-to-panel time for scripted taps. Stops QIDI's
# touchscreen app while it runs and starts it again after, and puts the backlight back as it was.
#
#   sh measure.sh DIR [SECONDS]
#
# DIR holds vo-services and print_relay.py and gets the logs. Nothing is sent to Klipper; nothing moves or heats.
set -u
DIR=$1
SECONDS_EACH=${2:-60}
BACKLIGHT=/sys/class/backlight/backlight/brightness
cd "$DIR" || exit 1
BRIGHTNESS=$(cat "$BACKLIGHT" 2>/dev/null || echo "")
VO_PID=""
RELAY_PID=""

restore() {
  [ -n "$VO_PID" ] && kill "$VO_PID" 2>/dev/null
  [ -n "$RELAY_PID" ] && kill "$RELAY_PID" 2>/dev/null
  [ -n "$BRIGHTNESS" ] && echo "$BRIGHTNESS" > "$BACKLIGHT" 2>/dev/null
  systemctl --no-ask-password start qidi-client
  echo "qidi-client: $(systemctl is-active qidi-client)"
}
trap restore EXIT INT TERM

ticks() { awk '{print $14 + $15}' "/proc/$1/stat"; }
hz=$(getconf CLK_TCK)

# One run: start the VO screen, wait for its first frame with Klipper's status, settle, then measure CPU over
# SECONDS_EACH and tap the rail ten times.
run() {
  name=$1
  rm -f "run-$name.log" ctl
  mkfifo ctl
  VO_SCREEN_LOG="$DIR/run-$name.log" VO_SCREEN_CONTROL="$DIR/ctl" ./vo-services screen &
  VO_PID=$!
  i=0
  while ! grep -q first-ready-frame "run-$name.log" 2>/dev/null && [ $i -lt 100 ]; do sleep 0.1; i=$((i + 1)); done
  sleep 10
  t0=$(ticks "$VO_PID")
  sleep "$SECONDS_EACH"
  t1=$(ticks "$VO_PID")
  cpu=$(awk -v d=$((t1 - t0)) -v hz="$hz" -v s="$SECONDS_EACH" 'BEGIN { printf "%.2f", d / hz / s * 100 }')
  n=0
  while [ $n -lt 10 ]; do
    echo "tap 41 170" > ctl
    sleep 1.5
    echo "tap 41 98" > ctl
    sleep 1.5
    n=$((n + 1))
  done
  rss=$(awk '/VmRSS/ {print $2}' "/proc/$VO_PID/status")
  hwm=$(awk '/VmHWM/ {print $2}' "/proc/$VO_PID/status")
  file=$(awk '/RssFile/ {print $2}' "/proc/$VO_PID/status")
  kill "$VO_PID"
  wait "$VO_PID" 2>/dev/null
  VO_PID=""
  first=$(grep -m1 ' first-frame' "run-$name.log" | sed 's/.* at \([0-9]*\) ms.*/\1/')
  ready=$(grep -m1 'first-ready-frame' "run-$name.log" | sed 's/.* at \([0-9]*\) ms.*/\1/')
  taps=$(grep -o 'touch-to-panel [0-9.]*' "run-$name.log" | awk '{print $2}' | sort -n | awk '{a[NR]=$1} END {printf "median %.1f ms, max %.1f ms over %d", a[int((NR+1)/2)], a[NR], NR}')
  echo "$name: CPU ${cpu}% over ${SECONDS_EACH} s, RSS ${rss} kB (peak ${hwm} kB, program pages ${file} kB), first frame ${first} ms, first frame with Klipper ${ready} ms, tap to panel ${taps}"
}

systemctl --no-ask-password stop qidi-client || exit 1
sleep 1
run idle
python3 print_relay.py --listen "$DIR/print.sock" &
RELAY_PID=$!
sleep 1
export VO_MOONRAKER_SOCKET="$DIR/print.sock"
run printing
