# Design

## Context

- The VO screen formats every time of day itself as `{hour}:{minute:02}` (`vo-screen/src/data/format.rs` `clock`,
  `data/time_zone.rs` `clock`) and reads no locale. It already reads Fluidd's `uiSettings` from Moonraker's database
  about once a minute (`app.rs` `request_identity`, `State::set_fluidd_settings`).
- Fluidd keeps its clock in `uiSettings.general.timeFormat` in Moonraker's `fluidd` namespace: `iso` (its default when
  the key is absent, 24-hour), `hours24`, or `hours12`. QIDI's Fluidd and the fork read the same key.
- Valve Oil UI formats through `locale()` (`ui/src/i18n/index.ts`), whose hour cycle comes from the per-browser
  `clockStore` (`vo-clock`) added in #615, unreleased in 26.12.06.1. Its database rule (`ui/src/state/database.ts`) is
  that a setting Fluidd also shows lives in Fluidd's namespace.
- `vo-status` owns the time zone (`status/time_zone.rs`, record `.vo_time_zone.json`) and answers `GET api/status`,
  which Valve Oil UI polls every 2–10 s and the VO screen polls too. It has no background loop of its own.
- `vo-common/src/tz.rs` already reads `zone.tab` for the zone list, with a fallback when a printer has none.
- The printer's OS locale is `C.UTF-8` (a Max 4 field report), and other locales likely aren't generated.

## Goals / Non-Goals

**Goals:**
- One stored value every display reads, with no Fluidd fork change.
- The guess and the record of who set the clock live in one place, `vo-status`.

**Non-Goals:**
- Date order, number formats, first day of the week, or language. Valve Oil UI keeps #614's browser-region dates.
- QIDI's touchscreen app, which formats its own times.
- Live updates in an open Fluidd tab. Fluidd reads its settings when it loads.
- The OS locale.

## Decisions

### Fluidd's `timeFormat` is the printer's clock
Alternatives: a Valve Oil key in `valve_oil_ui`, with a fork patch so Fluidd follows it, or setting the OS locale.
Fluidd's key already exists, is already printer-wide, and is already what QIDI's Fluidd shows, so reusing it needs no
fork release and nothing to keep in sync. Readers map `hours12` to 12-hour and anything else, absent included, to 24-hour.
A 24-hour pick keeps an existing `iso` or `hours24` value and otherwise writes `hours24`.

### Valve Oil's guess writes `hours12` or nothing
The guess for a 24-hour country leaves the key absent, or removes a `hours12` that Valve Oil wrote, so Fluidd's own
default stays in charge there and most printers' databases don't change at all.

### The record says whether the clock follows the zone
`.vo_clock.json` in printer_data holds `{"follows": bool, "wrote": "hours12" | null}`. Without it the clock follows the
zone and Valve Oil wrote nothing. On each settle, with the value read from Moonraker:
1. If `follows` and the value isn't `wrote` (absent counts as `null`), something else set it: `follows` becomes false.
   A printer whose Fluidd time format someone set before this release is not touched.
2. If `follows`, the wanted value is `hours12` when the zone's country is a 12-hour region, else absent. When it
   differs from the value, Valve Oil writes or deletes the key and saves `wrote`.
3. The status reports `clock: {"hours": 12|24, "follows_zone": bool, "country": "US"|null, "zone_hours": 12|24}`,
   where `zone_hours` is the clock the zone gives, which **From time zone** names.

A Fluidd pick that happens to equal what Valve Oil wrote looks the same as no pick. That printer keeps following its
zone, which already gave it that clock, so it changes only if the zone moves to another country.

`POST api/clock {"clock": "zone"|"12"|"24"}` sets `follows` to true and settles, or sets `follows` false and writes the
picked value. It answers with the new `clock` block.

### Settling runs on a minute timer in `vo-status`, and on status reads
A thread in `vo-status` settles the clock when the service starts and every minute after. `GET api/status` and
`GET api/clock` settle too, through the same mutex and a 30 s cache of the Moonraker read, so every reader shares one
database read, and setting the zone through the service drops the cache so the next read settles at once. The VO screen
polls the status only while its Settings tabs show and Fluidd never asks `vo-status`, so without the timer an install
that set the zone would leave the clock unsettled until someone opened Valve Oil UI. If Moonraker doesn't answer,
nothing is written and the status reports the last value read, or 24-hour.

### Country from `zone.tab`, 12-hour regions from CLDR
`tz.rs` gains `country(zone)` from `zone.tab` (`zone1970.tab`'s first country when `zone.tab` is missing; none when
neither has the zone, as for UTC and `Etc/*`). The 12-hour regions are CLDR's `supplemental/timeData` regions whose
`_preferred` is `h`, kept as a sorted constant with the CLDR version in its comment and a test that the list is
sorted, unique, and holds US, CA, AU, IN and not GB, DE.
Alternative: the country from the install's IP lookup (`ipapi.co/country/`). It's only known at install, and only from
ipapi.co, not from `worldtimeapi.org` or an operator's pick. The zone is known everywhere the clock is needed.

### Valve Oil UI reads `api/clock`, not the database
`locale()` takes its hour cycle from the printer's clock (`h12` or `h23`), whatever the browser's language. Valve Oil
UI polls the status only while the Updates screen shows, so `src/state/printer-clock.ts` reads `GET api/clock` at start,
every minute, and when the page shows again. The `clockStore` holds its `hours`, so the existing remount on change
carries over. It starts from the last
value this browser saw (`vo-printer-clock`, a cache, not a choice), else the browser's own, so a reload doesn't flash
the wrong clock. `vo-clock` is removed when found. The Clock row posts `api/clock` and shows each option's sample time;
**From time zone** shows the clock it gives, for example "From time zone (12-hour)".

### The VO screen reads Fluidd's settings, and picks through the status service
`set_fluidd_settings` takes `general.timeFormat`, so the VO screen follows a Fluidd pick on its next read without
waiting for `vo-status`. `format::clock` and the time zone row take the clock: 12-hour draws `3:04 PM`; standby's big
clock draws the AM/PM in a smaller size beside the digits and measures `88:88 PM`. Settings → About gets a Clock row
in the time zone's card, with **From time zone (N-hour)**, **12-hour**, and **24-hour** segments posting `api/clock`, as
the time zone row posts `api/time-zone`; the version rows below shrink from 56 to 52 px to fit. The follow state shown comes from the status's `clock` block.

### Support bundle
Printer details gain `Clock: 12-hour, from the time zone (US)`, `Clock: 24-hour, chosen (hours24)`, or
`Clock: unknown, Moonraker didn't answer`, after the time zone line. Chosen shows Fluidd's raw value only when it is one of the three
known names, else `other`. `valve-oil/clock.json` is the record, beside `valve-oil/time-zone.json`.

### Uninstall
`installer/runtime/printer_clock.py`, from uninstall after the host changes have stopped `vo-status`, reads the record. When `follows` is true and Fluidd's value is still `wrote`, it
deletes the key through Moonraker's HTTP API, then removes the record. If Moonraker doesn't answer, the key stays,
since it's a display preference that matches the printer's region, and uninstall goes on.

## Risks / Trade-offs

- [A printer without `zone.tab` or `zone1970.tab` never guesses 12-hour] → Check the three test printers' tzdata
  before building. If one lacks both, embed the zone→country rows for the 12-hour regions only.
- [US operators who liked Fluidd's 24-hour default see 12-hour after updating] → The changelog says so, and one pick
  in any of the three places keeps 24-hour for good.
- [Two writers, Fluidd and `vo-status`, on one key] → `vo-status` writes only while following, and a value it didn't
  write ends following, so it never fights a pick.
- [An open Fluidd tab shows the old clock until reloaded] → Accepted. Fluidd caches its settings per load.
- [Settling adds Moonraker database reads] → One a minute from the timer, and at most one per 30 s from status reads,
  shared by all readers.

## Migration Plan

Nothing runs at install. `vo-status` settles the clock when it starts after the update, so a printer whose zone
Valve Oil set earlier gets its guess then. A rollback to an earlier release leaves Fluidd's `hours12`, which earlier
releases' Fluidd shows and their VO screen ignores. The CHANGELOG's 26.12.06.1 Clock line is rewritten, since that
version isn't released.
