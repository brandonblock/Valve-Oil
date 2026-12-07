## ADDED Requirements

### Requirement: Home's print card shows the print start's stages
While a print start runs, Home's print card SHALL list the start's stages as the printer reports them, in order, with those done ticked, the current one marked, and the ones to come plain, in place of the print's progress, and SHALL say the print is starting. Heating stages SHALL show their targets, loading filament the Box slot, and the bed mesh the saved mesh or that it is adaptive. The card SHALL keep its print actions during the start and SHALL show the progress again once the start ends.

#### Scenario: Start under way
- **WHEN** a print started from any UI is in its start
- **THEN** the card lists the stages with the current one marked, and Pause, Tune, and Cancel work as during the print

#### Scenario: Start ends
- **WHEN** the start ends and the print begins, or the print is cancelled or fails
- **THEN** the card shows no stages
