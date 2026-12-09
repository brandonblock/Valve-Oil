## Why

When the step lead is short, at each motion start after the toolhead was still and after a main-loop block, Valve Oil's Klipper generates up to 1.95 s of steps in one call and sends none of them until all are generated. With phase correction on (Plus 5, and the Max 4's profile), that call takes an estimated 170 ms at the median and up to 350 ms on the printers, while the first steps of a motion start are due 250 ms after it was planned. So the first steps can reach the boards late, which QIDI's mainboards run at once. Generating less at a time isn't an option, since the full catch-up is what keeps a later 0.6 s block (issues #454 and #469) from running the boards out of steps.

## What Changes

- A catch-up that starts with less than 0.7 s of steps ahead generates the steps up to 0.7 s ahead first and sends them to the boards, then generates the rest up to 2.2 s ahead in the same turn of Klipper's main loop. The lead when it ends, and the CPU it takes, are as before.
- The C helper's step generation takes a flag for a first part. With it, each stepper keeps back the compressed move that runs to the last step generated, since the next steps may extend it, so the split doesn't change how steps are grouped into moves. `c_helper.so` is rebuilt.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: catching up after a block or a stop sends the nearest steps before it generates the rest.

## Impact

- Valve Oil's Klipper: `klippy/extras/motion_queuing.py`, `klippy/chelper/steppersync.c`, `stepcompress.c`, their headers, `chelper/__init__.py` and `_chelper_cdef.py`.
- `installer/system/klipper_tree/c_helper.so` and its pinned hash and sources digest in `installer/runtime/klipper_tree.py`.
- Tests: `installer/tests/klipper/test_step_underrun.py`, `test_step_flush_parts.py` and its C harness.
