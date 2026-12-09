#!/bin/sh
# Measures the VO screen against its budget on a printer that isn't printing: CPU, memory, time to the first frame,
# and tap-to-panel time for scripted taps, on each screen it is asked for. Stops the touchscreen app that runs, the
# installed VO screen or QIDI's app, while it runs and starts it again after, and puts the backlight back as it was.
#
#   sh measure.sh DIR [SECONDS] [SCREENS]
#
# DIR holds vo-services and print_relay.py and gets the logs. SCREENS is any of home, printing (Home with a print's
# status stream from print_relay.py), files, box, control, settings, and standby; all but control by default. Each run
# starts the VO screen, taps the rail to the screen (or asks for standby), measures CPU over SECONDS (60 by default),
# then taps between Home and the screen TAPS times each way (10 by default), GAP seconds apart (1.5 by default).
# Nothing is sent to Klipper; nothing moves or heats. Each tap's frame is logged with its stages, page faults, and
# context switches (`tap-stages`). SAVER (clock, off, logo, gallery, spools, stats, or rain) runs every screen but
# printing through print_relay.py with Klipper's own status and that screensaver in place of the saved one, so
# standby can be measured with each screensaver without changing the printer's setting; its logs are
# run-<screen>-<saver>.log. With SAVER, standby comes from a sleep time of a minute, as it comes on a printer, rather
# than from the control file, so the screensaver reads what it shows as it would.
set -u
DIR=$1
SECONDS_EACH=${2:-60}
SCREENS=${3:-"home printing files box settings standby"}
TAPS=${TAPS:-10}
GAP=${GAP:-1.5}
SAVER=${SAVER:-}
BACKLIGHT=/sys/class/backlight/backlight/brightness
cd "$DIR" || exit 1
BRIGHTNESS=$(cat "$BACKLIGHT" 2>/dev/null || echo "")
VO_PID=""
RELAY_PID=""
APPS=""
for app in vo-screen qidi-client; do
  systemctl is-active --quiet "$app" && APPS="$APPS $app"
done

restore() {
  [ -n "$VO_PID" ] && kill "$VO_PID" 2>/dev/null
  [ -n "$RELAY_PID" ] && kill "$RELAY_PID" 2>/dev/null
  [ -n "$BRIGHTNESS" ] && echo "$BRIGHTNESS" > "$BACKLIGHT" 2>/dev/null
  for app in $APPS; do
    systemctl --no-ask-password start "$app"
    echo "$app: $(systemctl is-active "$app")"
  done
}
trap restore EXIT INT TERM

ticks() { awk '{print $14 + $15}' "/proc/$1/stat"; }
hz=$(getconf CLK_TCK)

# The rail's items, from the top: Home, Files, Box, Control, Settings, 72 px apart.
rail_y() {
  case $1 in
    files) echo 170 ;;
    box) echo 242 ;;
    control) echo 314 ;;
    settings) echo 386 ;;
    *) echo 98 ;;
  esac
}

# One run on one screen; the log is run-<log>.log.
run() {
  name=$1
  log=${2:-$1}
  : > "run-$log.log"
  [ -p ctl ] || mkfifo ctl
  VO_SCREEN_LOG="$DIR/run-$log.log" VO_SCREEN_CONTROL="$DIR/ctl" ./vo-services screen &
  VO_PID=$!
  sleep 0.5
  # A program that didn't start leaves nobody to read the control file, and the taps below would wait for good.
  if ! kill -0 "$VO_PID" 2>/dev/null; then
    echo "$log: vo-services didn't start (a folder mounted noexec, such as /dev/shm, can't run it)"
    VO_PID=""
    return 1
  fi
  i=0
  while ! grep -q first-ready-frame "run-$log.log" 2>/dev/null && [ $i -lt 100 ]; do sleep 0.1; i=$((i + 1)); done
  # After the screen has drawn every screen once, as an operator's first touch would come.
  sleep 3
  y=$(rail_y "$name")
  if [ "$name" = standby ] && [ -n "$SAVER" ]; then
    sleep 62
  elif [ "$name" = standby ]; then
    echo standby > ctl
  elif [ "$y" != 98 ]; then
    # Home is already on the screen, and a tap that changes nothing would count the next second's frame.
    echo "tap 41 $y" > ctl
  fi
  sleep 10
  t0=$(ticks "$VO_PID")
  sleep "$SECONDS_EACH"
  t1=$(ticks "$VO_PID")
  cpu=$(awk -v d=$((t1 - t0)) -v hz="$hz" -v s="$SECONDS_EACH" 'BEGIN { printf "%.2f", d / hz / s * 100 }')
  rss_idle=$(awk '/VmRSS/ {print $2}' "/proc/$VO_PID/status")
  n=0
  if [ "$name" = standby ]; then
    # One tap wakes it; then standby again, TAPS times.
    while [ $n -lt "$TAPS" ]; do
      echo "tap 400 240" > ctl
      sleep "$GAP"
      echo standby > ctl
      sleep "$GAP"
      n=$((n + 1))
    done
  else
    # Away from the screen and back, so every tap changes what's shown: Home and Files from Home.
    away=98
    [ "$y" = 98 ] && away=170
    while [ $n -lt "$TAPS" ]; do
      echo "tap 41 $away" > ctl
      sleep "$GAP"
      echo "tap 41 $y" > ctl
      sleep "$GAP"
      n=$((n + 1))
    done
  fi
  rss=$(awk '/VmRSS/ {print $2}' "/proc/$VO_PID/status")
  hwm=$(awk '/VmHWM/ {print $2}' "/proc/$VO_PID/status")
  file=$(awk '/RssFile/ {print $2}' "/proc/$VO_PID/status")
  kill "$VO_PID"
  wait "$VO_PID" 2>/dev/null
  VO_PID=""
  first=$(grep -m1 ' first-frame' "run-$log.log" | sed 's/.* at \([0-9]*\) ms.*/\1/')
  ready=$(grep -m1 'first-ready-frame' "run-$log.log" | sed 's/.* at \([0-9]*\) ms.*/\1/')
  taps=$(grep -o 'touch-to-panel [0-9.]*' "run-$log.log" | awk '{print $2}' | sort -n | awk '{a[NR]=$1} END {printf "median %.1f ms, p90 %.1f ms, max %.1f ms over %d", a[int((NR+1)/2)], a[int((NR*9+9)/10)], a[NR], NR}')
  echo "$log: CPU ${cpu}% over ${SECONDS_EACH} s, RSS ${rss_idle} kB on the screen, ${rss} kB after taps (peak ${hwm} kB, program pages ${file} kB), first frame ${first} ms, first frame with Klipper ${ready} ms, tap to panel ${taps}"
}

for app in $APPS; do
  systemctl --no-ask-password stop "$app" || exit 1
done
sleep 1
for screen in $SCREENS; do
  if [ "$screen" = printing ]; then
    python3 print_relay.py --listen "$DIR/print.sock" &
    RELAY_PID=$!
    sleep 1
    export VO_MOONRAKER_SOCKET="$DIR/print.sock"
    run printing
    unset VO_MOONRAKER_SOCKET
    kill "$RELAY_PID" 2>/dev/null
    RELAY_PID=""
  elif [ -n "$SAVER" ]; then
    sleep_arg=""
    [ "$screen" = standby ] && sleep_arg="--sleep 1"
    # shellcheck disable=SC2086
    python3 print_relay.py --listen "$DIR/saver.sock" --status real --screensaver "$SAVER" $sleep_arg &
    RELAY_PID=$!
    sleep 1
    export VO_MOONRAKER_SOCKET="$DIR/saver.sock"
    run "$screen" "$screen-$SAVER"
    unset VO_MOONRAKER_SOCKET
    kill "$RELAY_PID" 2>/dev/null
    RELAY_PID=""
  else
    run "$screen"
  fi
done
