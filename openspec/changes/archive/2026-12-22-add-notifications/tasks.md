# Tasks

## 1. Apprise

- [x] 1.1 Pin Apprise 2.4.0 and what it needs in `installer/package.yaml`, and carry the wheels in the bundle.
- [x] 1.2 Add `installer/system/vo_notify.py`, and verify its services, check, and send jobs with `installer/tests/host/test_vo_notify.py`.

## 2. The service

- [x] 2.1 Add `vo-services notify` with unit tests for each event, each reason, and each restart.
- [x] 2.2 Verify the API and the messages sent with `installer/tests/interface/test_notify.py`.
- [x] 2.3 Install, update, and uninstall its unit, route, and working files, and verify with the lifecycle tests.

## 3. Valve Oil UI

- [x] 3.1 Add Settings → Notifications in every language, with the form's addresses tested.
- [x] 3.2 Add the service to the fake printer.

## 4. Docs

- [x] 4.1 Add `docs/notifications.md`, its links, the rows in `docs/under-the-hood.md`, and the third-party notice.
- [x] 4.2 Add the `CHANGELOG.md` line.
