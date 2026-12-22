## ADDED Requirements

### Requirement: Operators set up notifications
Valve Oil UI's Settings SHALL let an operator add, edit, remove, and test up to 10 services that get messages about the printer, from every service Apprise knows that isn't a program on the printer itself. No account of Valve Oil's or Apprise's SHALL be needed. For each, the operator SHALL pick the events it gets and, where the service takes one, whether a camera photo goes along. An address Apprise doesn't recognize SHALL be refused with why.

#### Scenario: Adding a service
- **WHEN** an operator picks Telegram, enters the bot token and chat ID, and adds it
- **THEN** it is listed with the events that need someone or end a print and no photo, and Send test sends it a message and says whether the service took it

#### Scenario: Something is missing
- **WHEN** an operator fills in a service's user name without the password it goes with
- **THEN** the form names the field still needed, and the service can't be added

### Requirement: The printer sends notifications
The printer SHALL tell every service that picked it about a print that started, finished, was cancelled, or failed with Klipper's reason, a print that paused without the operator asking with why, its resume, and Klipper stopping. The operator's own pause and resume SHALL send nothing. Messages SHALL carry the printer's name and be in the VO screen's language. Sending SHALL NOT take memory or CPU a print needs.

#### Scenario: A tangled spool
- **WHEN** a print pauses because a Box slot's spool is tangled
- **THEN** the services that picked it get one message that the spool is tangled, and nothing more until the print resumes, pauses again, or ends

#### Scenario: Klipper restarts between prints
- **WHEN** Klipper stops and is ready again within 30 seconds with no print running
- **THEN** no message is sent

### Requirement: Each event is told once
One end of a print SHALL give one message, with the best reason known within a few seconds. A restart of the service, Moonraker, Klipper, or the printer SHALL neither repeat a message nor lose the end of a print. A message that fails SHALL be tried again for about 20 minutes, except one about a pause that is over, and Valve Oil UI SHALL show why the last message to a service failed.

#### Scenario: A power cut during a print
- **WHEN** the printer loses power during a print and starts again
- **THEN** one message says the print failed because the printer or Klipper restarted before it finished

#### Scenario: Wi-Fi is away
- **WHEN** a print finishes while the printer can't reach the service, and it can again 5 minutes later
- **THEN** the message arrives without its photo

### Requirement: Notification addresses stay on the printer
The addresses, which hold tokens and passwords, SHALL be readable only by the printer's own user. Valve Oil UI, the logs, and the support bundle SHALL NOT show one whole. Uninstall SHALL keep them for a later install and remove everything else notifications put on the printer. A printer with no service set up SHALL NOT be followed for notifications.

#### Scenario: Looking at a service set up before
- **WHEN** an operator opens a service to edit it
- **THEN** its address shows with its secrets masked, and saving without a new address keeps it
