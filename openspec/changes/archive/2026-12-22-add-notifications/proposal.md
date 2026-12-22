# Notifications

## Why

A printer that pauses for a tangled spool or an empty slot waits until someone looks at it. The beeper and the light only reach people in the room, and the only notifications to a phone come with OctoEverywhere or Obico, which also bring remote access and an account of their own. The maintainer asked for notifications through Apprise, set up in Valve Oil UI and built in, without this project maintaining code for each service.

## What Changes

- Settings has a Notifications section in Valve Oil UI. An operator picks one of Apprise's services, fills in what its address is made of or pastes its link, picks the events, and sends a test.
- A new service on the printer, `vo-notify`, follows the print and Klipper while a service is set up and sends each event once, with the reason Valve Oil already works out for a pause.
- Release bundles carry Apprise 2.4.0 and what it needs.

## What's left out

- The VO screen has no notification settings. They need tokens and addresses copied from another device, which a small touchscreen can't take. The screen's language decides the messages' language.
- Moonraker's own `notifier`. It tells only of a job's states, holds Apprise in memory for good, and lists addresses with their tokens to every client.
- Events that OctoEverywhere and Obico also send aren't held back when one of them is installed. The operator picks the events.
- Progress and first layer messages. Nobody asked for them.

## Capabilities

### Modified Capabilities

- `valve-oil-system`: setting up the services, what is told and when, and how addresses are kept.

## Impact

- New: `rust/vo-services/src/notify/`, `installer/system/vo_notify.py`, `installer/runtime/notify_service.py`, `ui/src/components/settings/Notifications.tsx`, `docs/notifications.md`.
- `installer/package.yaml` pins Apprise's wheels, and the bundle grows by about 4.5 MB.
- Fluidd's nginx site gets a `/vo-notify/` route that Moonraker authorizes as it does the other services'.
