## ADDED Requirements

### Requirement: How often the check asks for a new release
The update check SHALL ask GitHub for the selected feed's latest release only as often as the operator chose in Valve Oil UI or on the VO screen, every hour, 6 hours, 12 hours, day, week, or 30 days, and every 6 hours by default, which installs and updates keep. Check now SHALL always ask.

#### Scenario: Between checks
- **WHEN** the hourly run comes before the chosen time since GitHub last answered
- **THEN** it doesn't ask GitHub, and still shows the waiting release and does the rest of its work
- **AND** Last checked stays when GitHub was asked

#### Scenario: GitHub out of reach
- **WHEN** a run that asks GitHub gets no answer
- **THEN** the check says it couldn't check, and each hourly run asks again until GitHub answers

#### Scenario: A release waits on an enrolled printer
- **WHEN** automatic updates are on, a release is waiting, and a run comes inside the update window
- **THEN** the run asks GitHub, so a release published since the last answer is the one installed

#### Scenario: The update feed changes
- **WHEN** the operator turns experimental updates on or off
- **THEN** the next run asks GitHub, whatever the chosen time

### Requirement: A waiting release shows what changed
When a release newer than the installed one is waiting, Valve Oil UI and the VO screen SHALL list the What's Changed lines of each GitHub release after the installed one up to it, newest first, without their authors, and Valve Oil UI SHALL link each line to its pull request. The check SHALL read them before it takes the installer lock, only when it asked GitHub for the latest release.

#### Scenario: Several releases behind
- **WHEN** the printer runs a release three releases behind the latest
- **THEN** both Updates screens list the three releases' changes, newest first, leaving out a release whose notes are empty

#### Scenario: GitHub doesn't answer for the notes
- **WHEN** the notes can't be read from GitHub
- **THEN** the screens keep the notes last read, and the check does everything else as it would have

#### Scenario: Notes written after the release
- **WHEN** a release is published before its notes are written
- **THEN** the screens list the notes once a later check that asks GitHub reads them

#### Scenario: Far behind
- **WHEN** the printer is more than 30 releases, or 200 lines of changes, behind
- **THEN** the list stops there, and Valve Oil UI links GitHub's page of every change while the VO screen says more changes are on GitHub

#### Scenario: Nothing to show
- **WHEN** no newer release is waiting, the printer follows experimental updates, or the check has never read any notes
- **THEN** neither screen shows a list of changes
