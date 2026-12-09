# Proposal

## Why

The printer's displays each pick their own 12- or 24-hour clock. The VO screen always draws 24 hours, Fluidd uses its
own `timeFormat` setting (24 hours unless changed), and Valve Oil UI follows the browser, which often reports US
English, or the per-browser Clock from #615. An operator in the US sees `15:04` on the touchscreen and `3:04 PM` in the
browser, and an operator in Germany with an English browser sees the reverse. The printer's OS locale is `C.UTF-8`
with no region, so it can't settle this. Valve Oil already knows where the printer is from the time zone it sets at
install, which is enough to pick the clock most people there expect.

## What Changes

- One clock for the printer, 12-hour or 24-hour, that Valve Oil UI, the VO screen, and Fluidd all show. It is Fluidd's
  own time format setting in Moonraker's database, so Fluidd and QIDI's Fluidd follow it unchanged.
- Valve Oil sets it from the country of the printer's time zone, 12-hour where that country's usual clock is 12-hour,
  and keeps it following the zone until an operator picks a clock. A printer on UTC keeps 24 hours.
- Operators pick **From time zone**, **12-hour**, or **24-hour** in Valve Oil UI's Settings → General and on the VO
  screen's Settings → About, next to the time zone. A pick in Fluidd's own settings is a choice too.
- **BREAKING (unreleased)**: Valve Oil UI's per-browser Clock from #615 (`vo-clock` in localStorage, **Browser's clock**)
  goes away; the Clock row sets the printer's clock instead. 26.12.06.1 isn't released, so no operator has it yet.
- The VO screen draws 12-hour times with AM/PM when the printer's clock is 12-hour: the top bar, standby and the clock
  screensaver, the other screensavers' clocks, "done at", and the time zone row.
- Printers whose Valve Oil set the zone earlier get the guess at their first run of this release: a US printer's Fluidd
  and VO screen switch to 12-hour unless someone already chose Fluidd's time format.
- The support bundle's printer details say which clock the printer uses and why (from which time zone country, chosen,
  or the default), and the bundle holds Valve Oil's clock record.
- Uninstall removes the clock Valve Oil set when nobody has changed it since, and Valve Oil's record of it.
- The printer's OS locale is not touched.

## Capabilities

### New Capabilities
- `printer-clock`: the printer's 12- or 24-hour clock, shared by Valve Oil UI, the VO screen, and Fluidd; Valve Oil's
  guess from the time zone, the operator's choice, the support bundle's report of it, and uninstall.

### Modified Capabilities

None. The time zone rules in `printer-time-zone` don't change; the clock follows the zone they set.

## Impact

- `rust/vo-services/src/status/`: a new clock module (`GET`/`POST api/clock`, the guess, the record), the status read
  that runs the guess, and the support bundle's printer details and file list.
- `rust/crates/vo-common/src/tz.rs`: a zone's country from `zone.tab`, and the regions whose usual clock is 12-hour.
- `rust/crates/vo-screen/`: `format::clock` and the time zone row follow the clock; a Clock row on Settings → About.
- `ui/src/i18n/`, `ui/src/components/settings/General.tsx`: `locale()` takes the hour cycle from the printer's clock;
  the Clock row posts to `api/clock`; `vo-clock` is dropped.
- `installer/runtime/uninstall.py`: removes Valve Oil's clock when it is still the one it set.
- Docs: `docs/valve-oil-ui.md` Clock, `docs/settings.md`, `docs/vo-screen.md`; `CHANGELOG.md` 26.12.06.1's Clock line.
- No change to the Fluidd fork. Moonraker's `fluidd` namespace gains `uiSettings.general.timeFormat` = `hours12` on
  printers in 12-hour countries.
