## 1. Reactor

- [x] 1.1 Keep due times in a heap in `klipper/klippy/reactor.py` and run each pass in registration order, with pauses, unregistered timers, held entries and the next wake time as the list scan had them. Keep `_timers` as the list of registered timers.
- [x] 1.2 `installer/tests/klipper/test_reactor_timers.py`: the previous timer code and the heap on the same scripts, compared unsorted, for registration order, `pause(NOW)` behind due timers (toolhead yield and `vo_klipper_fixes` move slice), timers changed from callbacks, the early wake, `_timers`, and 400 randomized scripts with pauses, completions, mutexes, file and async callbacks, long callbacks and an exception.

## 2. Batch mode

- [x] 2.1 The field print (`gear-knob`) through Valve Oil's Klipper in batch mode, from a file and through `virtual_sdcard`, with and without mesh fade: the same timer runs at the same times on a deterministic clock (8,210 runs from a file, 8,928 through `virtual_sdcard`), the same planned moves (`trapq_append` hash), and the same step streams per MCU object. How messages for different MCU objects interleave varies from run to run in both trees, with the C serial queue's thread.
- [x] 2.2 Reactor dispatch per wake and per pause, and the field run's main-thread CPU, before and after. In the bullseye container a wake with one due timer went from 2.49 to 1.62 µs, a yield from code already resumed from 2.78 to 1.91 µs, a `register_callback` from 3.75 to 3.07 µs, and a callback's first pause from 6.30 to 6.41 µs. The batch runs' main-thread CPU didn't change beyond 1%; batch mode has 7 to 11 timers.

## 3. Printers

- [x] 3.1 Smart 5 on Valve Oil's Klipper, idle, Klipper's main-thread CPU from `/proc` for 10 minutes, three times on an origin/dev build and three times on this build: 1.96, 1.85 and 1.80% of a core before, 1.96, 1.91 and 1.87% after, at 13 to 16 main-thread wakes a second. Idle wakes are too few for the saving to show.
- [ ] 3.2 A print on Valve Oil's Klipper: `Reactor busy` lines, `print_stall`, `buffer_time`, no "ran out of steps", and Klipper's CPU over the print, against the same print before.
