## Context

`motion_queuing._flush_handler` tops the step lead up to 2.2 s in one `steppersyncmgr_gen_steps` call whenever it is under 1.7 s (`openspec/changes/archive/2026-12-07-harden-xy-against-step-underruns/design.md`, "Step generation catches up at once after a block"). That call starts every stepper's thread, waits for all of them, and only then hands each MCU's messages to its serial queue (`steppersync.c`, `steppersync_flush` and `serialqueue_send_batch`). At a motion start after the toolhead was still, the toolhead restarts 0.25 s ahead of the boards and the lookahead hands over up to 2.5 s of moves, so the call generates up to 1.95 s of motion. With phase correction on, the X and Y threads do about 4.9 times the work, and the call takes an estimated 170 ms at the median and up to 350 ms on the printers, against the 250 ms before the first steps are due.

## Decisions

### Split the catch-up, not cap it

Capping the catch-up would leave a short lead exactly when the next block may come, which is what slipped the Max 4 in #454 and #469. Instead, when the lead is under 0.7 s, the handler makes two calls in the same run, with no reactor turn between them: the first generates and sends the steps up to 0.7 s ahead of the boards (upstream's own high mark), the second the rest up to 2.2 s as before. The lead when the handler returns, the work done, and the spec's catch-up are unchanged. The first steps reach the serial queue after the first call, about a quarter of the generation, instead of after all of it. A catch-up that starts with 0.7 s or more ahead is one call as before, since its nearest steps already went out.

The second call runs the flush callbacks (`toolhead._handle_step_flush`, `stepper._check_active`, phase correction's) and the trapq finalizing again, as each 0.25 s batch already does.

### Keep the steps grouped as one call would

A flush compresses the steps before its flush time into `queue_step` moves, each the longest run of steps one interval and add fit within the error limit. The last move can run up to the last step generated, and with more steps it would have been longer, so a flush at a new place can group the steps after it differently. Splitting with plain flushes changed 3,073 decoded extruder steps by up to 24 µs in part of a batch-mode print (within the 25 µs limit, as every 0.25 s batch boundary already is). So the first call passes `partial` to `steppersyncmgr_gen_steps`, and each stepper's flush (`stepcompress_flush_partial`) stops before a move that reaches the last step queued, leaving it for the second call. Every move it sends was found without looking past the steps it had, so it is the move one flush of the whole span finds. The deferred move goes out with the second call.

What still differs comes from where a generation ends, as at every 0.25 s batch today. A flush resets the base each later step's clock is converted from, and itersolve restarts its search at the end of a generation, which can catch or miss a back-and-forth step pair where a motor turns around. In the batch-mode field print with phase correction, the 614 split catch-ups moved 1,536 of 194 million steps by at most 0.94 µs and added or dropped such a pair 3 times. Those runs drive the real handler with a virtual printer clock, since plain batch mode flushes on its own schedule and its streams don't change at all.

### Considered: send part of one call

One call could send each stepper's messages once it has generated past 0.7 s while its thread goes on, which avoids the restart of itersolve's search. It needs a second handshake between the main thread and every stepper thread, and still changes the clock base for later steps. The two calls need no new synchronization.

## Risks

- A deferred move can start well before 0.7 s on a stepper running at constant speed, so that stepper's first steps of a catch-up go out with the second call. At a motion start the steppers accelerate from rest, which ends a move early.
- The extra call wakes every stepper thread once more per catch-up, a fraction of a millisecond on the printers. Catch-ups happen at motion starts and after blocks, not every flush.
