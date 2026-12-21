## Why

The Updates screens name a waiting release but not what's in it, so an operator deciding whether to update has to find the release on GitHub. The maintainer writes each release's What's Changed list on GitHub for that ([issue #853](https://github.com/thelegendtubaguy/valve-oil/issues/853)). The update check also asks GitHub for a new release every hour, which the maintainer wants every 6 hours by default, with the operator choosing how often.

## What Changes

- The update check asks GitHub for a new release every 6 hours by default, or every hour, 12 hours, day, week, or month as the operator chooses. The hourly runs between reuse GitHub's last answer. Check now always asks, and an enrolled printer that could install a waiting release asks every run.
- Valve Oil UI and the VO screen's Updates screens have **Check for updates** to choose it.
- When a release is waiting, the check reads the What's Changed section of each GitHub release after the installed one, and both Updates screens list it, newest first.
- The release workflow creates each release with GitHub's generated notes, which the maintainer then edits.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `install-and-update`: two new requirements, How often the check asks for a new release, and A waiting release shows what changed.

## Impact

- `installer/runtime/` (`auto_update.py`, `cli.py`, `update_check.py`, `update_window.py`, `valve_oil_status.py`, the new `release_notes.py`) and their tests.
- The status service (`rust/vo-services/src/status/`), Valve Oil UI's Updates screen, and the VO screen's Settings → Updates.
- `.github/workflows/publish-release-installer.yml`.
- `README.md`, `docs/`, and `CHANGELOG.md`.

Fluidd's Valve Oil settings get neither, since Valve Oil UI replaces them. The experimental channel shows no notes, since the `prerelease` release has none.
