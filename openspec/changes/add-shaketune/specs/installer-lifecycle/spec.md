# Spec Delta

## ADDED Requirements

### Requirement: A hand-installed Shake&Tune is removed
Install and update SHALL remove Shake&Tune that the operator installed by hand into QIDI's Klipper, after the config backup, because Valve Oil's own Shake&Tune replaces it on both Klippers. The removal SHALL take only what belongs to that install, and SHALL leave earlier Shake&Tune results in place. Uninstall SHALL NOT put it back.

#### Scenario: Install finds a hand install
- **WHEN** install or update finds `klippy/extras/shaketune` in QIDI's Klipper as a link into an upstream Shake&Tune checkout
- **THEN** the link, the checkout, Moonraker's update entry for it, links in the config folder into the checkout with the `[include]` lines that load them, and the operator's `[shaketune]` section are removed
- **AND** the install's summary lists what it removed, and Shake&Tune's commands run Valve Oil's tools after Klipper restarts

#### Scenario: Upstream is loaded again later
- **WHEN** the operator installs upstream Shake&Tune again after Valve Oil
- **THEN** Klipper starts, and Valve Oil's tools leave upstream's commands alone until the next install or update removes it

#### Scenario: Something else is at that path
- **WHEN** `klippy/extras/shaketune` is a regular file or folder, or a link that doesn't lead to an upstream Shake&Tune checkout
- **THEN** the install leaves it and everything else alone and says so in its summary
