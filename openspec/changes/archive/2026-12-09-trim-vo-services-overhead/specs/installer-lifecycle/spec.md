# Spec Delta

## ADDED Requirements

### Requirement: Valve Oil's Klipper answers status queries at once
Valve Oil's Klipper SHALL answer a status query that isn't a subscription with the objects' status when it is asked, rather than at the next pass of its subscription updates, and SHALL keep sending each subscriber every change once a second as before.

#### Scenario: A client asks for the printer's state
- **WHEN** a client, through Moonraker or Klipper's API socket, queries the status of Klipper's objects without subscribing, as Valve Oil's status service does
- **THEN** Klipper answers at once with the fields asked for, each field it doesn't have as null and an object it doesn't have as empty
- **AND** the next subscription update still carries every change since the last one, including a change the query already showed
- **AND** a Box temperature reads as the subscription last reported it while it stays within 0.1 °C of that

### Requirement: The add-ons page reads add-ons' state without repeating work
The add-ons service SHALL keep the add-on list it read across its own restarts and the printer's, while the package, the add-ons' folders and records, the unit files, and the home folder stay as they were when it was read and the service's program is the same. Each installed add-on's service state SHALL be read when the list is asked for. Tailscale's and ZeroTier's connection state SHALL be at most one poll of the page old, 10 seconds, and SHALL be current after an action of theirs.

#### Scenario: The printer starts with nothing changed
- **WHEN** the add-ons service starts and the list it kept was read by the same program from what is on disk now
- **THEN** it answers with that list at once, without running `addons.sh list`
- **AND** a changed package, add-on, unit, or home folder, or another program build, reads the list again as at a first start

#### Scenario: An add-on's service stops
- **WHEN** an installed add-on's service stops or fails after the list was read
- **THEN** the next list the page gets shows the service's state now

#### Scenario: Several viewers or a running change
- **WHEN** the page polls more often than every 10 seconds, because a change runs or more than one page is open
- **THEN** Tailscale's and ZeroTier's programs are asked once in 10 seconds, and their actions (log in, log out, join, leave) and finished add-on changes are followed by a fresh answer
