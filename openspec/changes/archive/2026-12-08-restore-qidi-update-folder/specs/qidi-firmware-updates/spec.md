# Spec Delta

## MODIFIED Requirements

### Requirement: Pending work is shown wherever the operator looks
While a release, a firmware update, or a board flash is waiting, `vo_printer_warnings.warnings` SHALL list it without a Klipper restart, and Fluidd and Valve Oil UI SHALL show a Valve Oil section with the installed release, the printer's QIDI firmware, each board's firmware, and what is waiting. A waiting release is either a newer one or the installed release installed again, and SHALL be shown as which it is.

#### Scenario: Automatic updates are off
- **WHEN** the update check finds a newer release or a firmware update on a printer that is not enrolled
- **THEN** nothing is installed, and the warning says an update is waiting and that the installer has to be run

#### Scenario: Automatic updates are on
- **WHEN** the update check finds the same on an enrolled printer that cannot update yet
- **THEN** the warning says an update is waiting and why it has not run

#### Scenario: Valve Oil has to be installed again
- **WHEN** the update check finds the installed release no longer installed as it installs it, such as after QIDI's package emptied the config folder
- **THEN** the warning and the Valve Oil section say that Valve Oil needs to be installed again, without naming it as a newer release
- **AND** an install of that release ends the wait without waiting for the next check

#### Scenario: Only authorized same-origin requests change settings
- **WHEN** a client reads the Valve Oil section's data or changes a setting in it
- **THEN** the request is served only under the same authorization and same-origin rules as the add-ons route

#### Scenario: A dev build is named and its failing check is not reported
- **WHEN** the installed release was installed from a dev bundle
- **THEN** the Valve Oil section marks the release as a dev build with its commit
- **AND** a failed update check is not reported there, while a release build's failed check is

#### Scenario: Finished updates do not stay forever
- **WHEN** an update has finished
- **THEN** its result is shown until the operator closes it, and a successful result for at most a day after it finished
- **AND** a failed or stopped result stays until it is closed or a later update replaces it, and an install of Valve Oil that finishes after it, however it was started, replaces it with the install's result

#### Scenario: A problem is reported with a support bundle
- **WHEN** the operator chooses to report a problem from the Valve Oil section
- **THEN** this project's bug report form opens with the printer, its details from files only, and the install channel filled in
- **AND** the browser downloads a support bundle holding the newest part of `klippy.log` and `moonraker.log` and of their last rotated copies, the Box link log, the kernel's messages about USB devices, hubs, and drives since the printer started, the last Update now, add-on change, and QIDI firmware update logs, the USB hand-off's log, the newest install and uninstall logs, Valve Oil's status, and the printer details
- **AND** the bundle is fetched under the same authorization as the section's data, one at a time, and changes nothing on the printer
- **AND** the form's logs field says the bundle was downloaded to the browser's downloads folder and asks for it to be attached

#### Scenario: The support bundle is downloaded from Diagnostics
- **WHEN** the operator chooses to download the support bundle from Valve Oil UI's Diagnostics fault check
- **THEN** the browser downloads the same support bundle, and no issue opens

#### Scenario: The update folder can't be read
- **WHEN** the update check can't read the printer's QIDI firmware because QIDI's update folder is empty and couldn't be put back
- **THEN** the Valve Oil section says QIDI's update folder is empty and how to get QIDI's files back, instead of saying the installed state or firmware couldn't be read

