# Spec Delta

## MODIFIED Requirements

### Requirement: Nothing stays lit in one place
Every screensaver but Off SHALL move or drift across the panel, so that no part of it stays in one place for more than a few minutes, and SHALL stay within the VO screen's CPU limits while it moves.

#### Scenario: Hours idle
- **WHEN** the clock shows for hours on an idle printer
- **THEN** its column has moved across the screen a step each minute, reaching each side of the room it has, rather than staying in the middle

#### Scenario: A moving screensaver
- **WHEN** Logo, Rain, or Spools shows
- **THEN** only the parts that move are drawn again, once a second

### Requirement: System actions go through Valve Oil's status service
The VO screen SHALL offer Valve Oil updates, update checks, uninstall, the touchscreen switch, and Wi-Fi only through the status-service actions VO UI uses, with the same refusals and progress. The VO screen SHALL run no system commands itself and SHALL NOT run as root. Settings SHALL stop asking the status service for Valve Oil's status once the VO screen has gone its sleep time without a touch, whether it slept or a print kept it lit, and SHALL ask again at the next touch.

#### Scenario: Update from the VO screen
- **WHEN** an operator starts a Valve Oil update from the VO screen
- **THEN** the update runs as it would from VO UI, and both show its progress and result

#### Scenario: Settings left open through a print
- **WHEN** Settings is left open during a print and nobody touches the VO screen for longer than its sleep time
- **THEN** the VO screen stops asking the status service for Valve Oil's status until the next touch, which asks at once
