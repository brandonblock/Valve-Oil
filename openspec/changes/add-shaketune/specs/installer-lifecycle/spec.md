# Spec Delta

## ADDED Requirements

### Requirement: A hand-installed Shake&Tune is taken over
Install and update SHALL take over Shake&Tune that the operator linked into QIDI's Klipper, so that Valve Oil's own Shake&Tune serves both Klippers. The takeover SHALL remove only that link and Moonraker's update entry for its checkout, and record both for uninstall. It SHALL leave the checkout, the operator's `[shaketune]` section and options, their macros and earlier results in place. The `[shaketune]` section SHALL load Valve Oil's module, which accepts every upstream option.

#### Scenario: Install finds a hand install
- **WHEN** install or update finds `klippy/extras/shaketune` in QIDI's Klipper as a link into a Shake&Tune checkout
- **THEN** the link and any `[update_manager]` section for that checkout are removed and recorded, and the install's summary says Valve Oil's Shake&Tune replaces it
- **AND** after Klipper restarts, the operator's `[shaketune]` section loads, and Shake&Tune's commands run Valve Oil's tools on both Klippers

#### Scenario: Upstream is still loaded
- **WHEN** upstream Shake&Tune is loaded by QIDI's Klipper, because the link was put back after an install
- **THEN** Klipper starts, and Valve Oil's tools leave upstream's commands alone

#### Scenario: Something else is at that path
- **WHEN** `klippy/extras/shaketune` is a regular file or folder, or a link that doesn't lead to a Shake&Tune checkout
- **THEN** the install leaves it and the Moonraker section alone and says so in its summary

#### Scenario: Uninstall after a takeover
- **WHEN** uninstall runs after a takeover, and the recorded checkout still exists
- **THEN** the link and the Moonraker section are put back as they were
- **AND** if the checkout is gone, uninstall says that the `[shaketune]` section needs Shake&Tune reinstalled or the section removed
