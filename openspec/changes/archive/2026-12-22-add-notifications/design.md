# Design

## Apprise runs only while a message goes out

Apprise takes about 55 MB while it runs, on boards with about 200 MB free. `vo-notify` is part of `vo-services` and stays small. For each job it starts `installer/system/vo_notify.py`, which loads Apprise, answers in JSON, and exits. It runs at the lowest priority on CPU 0, away from Klipper, doesn't start with less than 90 MB available, and is the first process the kernel ends when memory runs out. The bundle carries Apprise as wheels, unpacked into `~/.cache/valve-oil/notify/` the first time and again when the wheels change.

## The form comes from Apprise

`vo_notify.py services` turns Apprise's own description of each service into fields and the addresses they make, so a new Apprise release brings its services without a change here. A set of filled fields that makes no address can't be saved. Field names are Apprise's, in English.

## Telling an event once

`watch.rs` compares the printer with what was last told, which it keeps in a file. An end waits 5 s for a better reason, since a print error or a slipped motor also cancels the print. A Klipper stop without a print waits 30 s, past a restart. A print that was running when the connection was lost and is gone after it was interrupted, or finished if Klipper says so. The pause's reason is `vo_load_alert`'s, which already leaves out the operator's own pauses and those QIDI's recovery resumes by itself.

## Addresses

An address holds the service's token. It is in `~/printer_data/valve_oil/notifications.json`, mode 0600, outside the folders Moonraker serves, and goes to `vo_notify.py` on standard input. The API returns it masked by Apprise, and errors have its parts taken out.
