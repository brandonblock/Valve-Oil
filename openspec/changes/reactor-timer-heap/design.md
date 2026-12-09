## Context

Klipper's reactor (`klipper/klippy/reactor.py`) keeps its timers in a list. Each pass of `_check_timers` walks the list and runs every timer due at the pass's eventtime, and `register_timer`, `unregister_timer` and every `pause()` from the main dispatch greenlet copy the list. Valve Oil already folded the pass's next wake time into a local variable. QIDI's compiled modules use only `register_timer`, `update_timer`, `unregister_timer`, `register_callback`, `NOW` and `NEVER`. `vo_klipper_health` reads `reactor._timers` as the list of registered timers.

## The order the list scan has

- A pass runs the timers due at its eventtime in registration order, not due-time order. It judges each timer by its waketime when it reaches it, so a callback can make a later-registered timer due, or not due, within the pass.
- Each timer runs at most once a pass. A timer registered during a pass, a timer whose callback returns a time already due, and an earlier-registered timer made due by a later callback wait for the next pass.
- A timer unregistered during a pass, before the pass reaches it, is still in the pass's copy of the list, and runs if it is made due again before the pass reaches it.
- A timer callback that pauses on the dispatch greenlet registers a timer for the paused greenlet at the end of the list and starts a new pass from the first timer on another greenlet. The paused code resumes when that pass reaches its timer, after every other due timer. The rest of the first pass is dropped, and its timers run in the new pass. This is what makes `pause(NOW)` a yield.
- The next wake time is reset at the start of a pass, lowered by every `register_timer` and `update_timer` during it, and at the end lowered to the earliest waketime the scan saw for each timer as it passed it. A timer moved later after the scan passed it still leaves its earlier time, and the loop wakes for it. A pass ended by a pause folds the minimum it had reached, and the callback's return, when the callback returns.

## Decisions

- **Heap of entries, list kept.** Due times go in a heap of `(waketime, seq, timer)`. An entry is current while it equals its timer's waketime; others are dropped when they reach the top. `_timers` stays the copy-on-write list of registered timers in registration order, so code that walks it sees what it saw.
- **Pass in registration order.** A pass moves the heap's due entries into a second heap keyed by registration number and runs them in that order, taking in entries that callbacks make due as it goes. An entry for a timer the pass has passed, or registered during the pass, is held for the next pass. A timer is judged by its waketime when the pass reaches it, and queued at most once per pass.
- **Pause.** A pause on the dispatch greenlet from a timer callback ends the pass: its queued and held entries go back to the heap, and the minimum the scan would have reached is computed from the timers registered before the pausing one and kept on the greenlet for when the callback returns. The paused greenlet's timer is registered last as before, so the new pass runs every other due timer first.
- **Same wake times.** When a timer the pass has passed changes, its waketime from when the pass passed it is kept for the pass. The pass ends with the minimum of those, the waketimes callbacks returned, and the heap's first current entry. With the values `register_timer` and `update_timer` fold in, the result is the list scan's next wake time.
- **Exceptions.** A callback's exception ends the pass. The next pass first puts its queued entries back, so Klipper's shutdown pass after an unhandled exception sees every timer.

## Rejected

- The review's prototype ordered a pass by due time, so a `pause(NOW)` entry at time 0 ran before timers already due. Keying yields at the current time instead would still differ wherever two due timers' due times and registration order disagree.

## Risks

- The reactor is under every module. A test compares this code with the previous list scan over scripted cases and 400 randomized scripts, and batch mode compares the field print's firing sequence, planned moves and step streams.
