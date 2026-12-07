# Spec Delta

## ADDED Requirements

### Requirement: A hand-installed Shake&Tune is taken over
Install and update SHALL take over Shake&Tune that the operator installed by hand into QIDI's Klipper, so that Valve Oil's own Shake&Tune serves both Klippers. The takeover SHALL do the following:
- remove only the link in QIDI's `klippy/extras` that points into a Shake&Tune checkout
- remove Moonraker's update entry for that checkout
- record both so uninstall can put them back

It SHALL leave the checkout, the operator's `[shaketune]` section and its options, the operator's Shake&Tune macros file, and earlier results in place. Valve Oil's Klipper module for the `[shaketune]` section SHALL accept every upstream option, use the ones that apply, and ignore the rest. When upstream Shake&Tune is still loaded, Valve Oil's tools SHALL leave its commands alone, and Klipper SHALL start.

#### Scenario: Install finds a hand install
- **WHEN** install or update finds `klippy/extras/shaketune` in QIDI's Klipper as a link into a Shake&Tune checkout, and an `[update_manager]` section for that checkout in `moonraker.conf`
- **THEN** the link and the section are removed and recorded, and the install's summary says Valve Oil's Shake&Tune replaces it
- **AND** after Klipper restarts, the operator's `[shaketune]` section loads Valve Oil's module, and Shake&Tune's commands run Valve Oil's tools on both Klippers

#### Scenario: Something else is at that path
- **WHEN** `klippy/extras/shaketune` is a regular file or folder, or a link that doesn't lead to a Shake&Tune checkout
- **THEN** the install leaves it and the Moonraker section alone and says so in its summary

#### Scenario: Uninstall after a takeover
- **WHEN** uninstall runs after a takeover, and the recorded checkout still exists
- **THEN** the link and the Moonraker section are put back as they were, so the operator's `[shaketune]` section loads upstream Shake&Tune again
- **AND** if the checkout is gone, uninstall says that the `[shaketune]` section needs Shake&Tune reinstalled or the section removed
