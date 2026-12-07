# Proposal

## Why

Valve Oil UI's heater − and + add or take away the step and stop at the heater's limits, so a step can land off the grid. With a step of 5 and a highest target of 68 °C, + from 65 goes to 68 and − from there goes to 63, and the operator can't get back to 65 with the buttons. The VO screen (`add-vo-screen`) steps targets as VO UI does, so VO UI needs the fixed stepping first.

## What Changes

- − and + step a heater's target through off, the lowest target the heater accepts, every multiple of the step above that and below the highest target, and the highest target.
- A target between stops, as a macro may set, goes to the next stop each way.
- + from off still starts at the heater's usual target, kept within its range.
- − is disabled at off and + at the highest target. A Box heater keeps its loaded-filament limit, and one its filaments lock can only be turned off.
- This applies wherever VO UI steps a heater target, which is the Tune panel's heaters, Control's heaters and Box heaters, and Control's temperature fans.

## Capabilities

### New Capabilities

- `valve-oil-temperature-controls`: How Valve Oil UI's − and + step a heater's target.

### Modified Capabilities

None.

## Impact

`ui/src/components/control/heaters.ts` gains the pure stepping function `targetSteps`, and `TargetStepper` uses it. The keypad and typed targets, the heater limits, and the commands sent are unchanged. The VO screen mirrors `targetSteps` and its test cases.
