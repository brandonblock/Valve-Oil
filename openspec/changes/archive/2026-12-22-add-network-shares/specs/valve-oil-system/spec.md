# Spec Delta

## ADDED Requirements

### Requirement: Operators set up a network share
Valve Oil UI's Settings SHALL let an operator set up, change, and remove one network share over SMB, NFS, or FTP, with its server, its folder, and, for SMB and FTP, a user name and password. Saving SHALL first open the share, and a share that can't be opened SHALL NOT be saved and SHALL say why. Files in Valve Oil UI and on the VO screen SHALL offer the share only once one is set up.

#### Scenario: Setting up a share
- **WHEN** an operator enters an SMB server, folder, user name, and password that work, and saves
- **THEN** Files offers the share in Valve Oil UI and on the VO screen

#### Scenario: A wrong password
- **WHEN** the server refuses the password
- **THEN** Settings says so, and the share set up before is kept

### Requirement: Print files are copied from the share before printing
The share's folders and print files SHALL be listed with their names, sizes, and dates. Picking a file SHALL copy it to the printer, show how far the copy is, and offer to cancel it, and SHALL then open the usual print dialog where it was picked. A print SHALL NOT read its file from the share, and nothing SHALL be written to the share.

#### Scenario: Printing a file from the share
- **WHEN** an operator picks a file on the share
- **THEN** it is copied into the printer's `Share` folder, and the print dialog opens with its thumbnail, filaments, and print time

#### Scenario: The page is closed during a copy
- **WHEN** the operator closes the browser while a file is being copied
- **THEN** the copy finishes and no print starts

### Requirement: Copies from the share are whole and stay
A copied file SHALL appear among the printer's files only once it is whole, and SHALL stay until the operator deletes it. Picking a file that hasn't changed since it was copied SHALL use that copy, and picking one that has SHALL replace it. A copy that would leave under 1 GB of storage free SHALL be refused.

#### Scenario: Printing the same file again
- **WHEN** an operator picks a file that was copied before and is the same on the share
- **THEN** the print dialog opens without copying it again

#### Scenario: Power is lost during a copy
- **WHEN** the printer loses power partway through a copy
- **THEN** no part of the file is among the printer's files, and the storage it took is free again after the printer starts

### Requirement: The share is left alone while the printer is busy
While a print runs or is paused, or Klipper is running a calibration or another command, the printer SHALL have no connection to the share and Files SHALL NOT offer it. A copy or listing under way when that begins SHALL end within 3 seconds without delaying the print. A printer whose state Moonraker doesn't give SHALL count as busy, and one whose Klipper has stopped SHALL NOT.

#### Scenario: A scheduled print starts during a copy
- **WHEN** a scheduled print's time comes while a file is being copied
- **THEN** the print starts on time, the copy ends, what it copied is removed, and Valve Oil UI says the copy stopped because a print started

#### Scenario: Between prints
- **WHEN** a print ends or is cancelled
- **THEN** Files offers the share again without a reload

### Requirement: Nothing on a share can hang the printer
Every use of the share SHALL end by itself, whatever the server or the network does. Connecting and signing in SHALL take at most 10 seconds, listing a folder at most 20 seconds in all, and a copy SHALL end once it gets less than 64 KB in 15 seconds. At a limit, the use SHALL be ended by force within 1 second without waiting for the server, also when the service that watches it hangs, and the operator SHALL be told that the server stopped answering.

#### Scenario: The server freezes during a copy
- **WHEN** the server stops answering partway through a copy and keeps the connection open
- **THEN** the copy ends within 16 seconds, what it copied is removed, and no process or connection of it is left while the server is still frozen

#### Scenario: A server that sends almost nothing
- **WHEN** a server keeps a copy going with a few bytes every second
- **THEN** the copy ends as one that stopped answering

#### Scenario: Restarting with a frozen server
- **WHEN** the operator restarts or shuts down the printer while a copy waits for a server that stopped answering
- **THEN** the restart or shutdown doesn't wait for the server, and the printer's own files, Moonraker, and Klipper worked normally meanwhile

#### Scenario: Wi-Fi is lost
- **WHEN** the printer's Wi-Fi drops during a listing or a copy
- **THEN** it ends within the same limits, and the share works again once Wi-Fi is back, without a restart

### Requirement: Share connections never pile up
The printer SHALL use the share for one thing at a time, over at most 3 connections, which SHALL close when that use ends, however it ends. No new use SHALL start before the last one's process and connections are gone. At most 4 requests SHALL wait their turn, for at most 20 seconds, and more SHALL be refused. A stop, crash, or restart of the share's service, an update, and an uninstall SHALL end its use and close its connections.

#### Scenario: Hundreds of folders on a server that doesn't answer
- **WHEN** 500 listings are asked for in a row while the server accepts connections and never answers
- **THEN** there is never more than one use of the share, and once the last request is answered no process, connection, open file, or partial copy of them is left

#### Scenario: The service is killed
- **WHEN** the service is killed during a copy
- **THEN** the copy's process and connections are gone within 1 second, and the next use works

### Requirement: The share is contacted only when an operator uses it
The printer SHALL contact the share only because an operator opened it, picked a file, or saved its settings. It SHALL NOT check the share in the background or try again by itself.

#### Scenario: The server is off for a day
- **WHEN** the share's server is off and nobody opens the share
- **THEN** the printer doesn't try to reach it

#### Scenario: Nobody uses the share
- **WHEN** nobody has used the share for a minute
- **THEN** none of its processes run on the printer, and the server has no connection from it

### Requirement: The share's password stays on the printer
The share's password SHALL be readable only by the printer's own user and SHALL NOT be shown in Valve Oil UI, the logs, the support bundle, or the list of running programs. Changing the server or the kind of share SHALL ask for the password again. Names from the server SHALL NOT let a copy be written outside the printer's `Share` folder. Uninstall SHALL keep the share's settings for a later install, and the copied files, and remove everything else of it.

#### Scenario: Pointing the share at another server
- **WHEN** someone changes the server's address without entering the password
- **THEN** the share isn't opened or saved, and the saved password isn't sent
