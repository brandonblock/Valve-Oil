# Notifications

[← Back to the docs](README.md)

The printer can send you a message when a print finishes, fails, or stops and needs you. It sends them itself, through [Apprise](https://appriseit.com/), which reaches ntfy, Discord, Telegram, Pushover, email, Home Assistant, and well over a hundred other services. There is no Valve Oil or Apprise account to make. You use your own account with the service you pick.

Set it up in Valve Oil UI under **Settings → Notifications**. **How to set it up** opens Apprise's page for the service, which says where to find each value the form asks for. After adding a service, use **Send test**.

If you don't use any of these services yet, ntfy is the quickest. Install its app on your phone, subscribe to a topic, and enter the same topic on the printer. Anyone who knows the topic's name can read it, so pick one that's hard to guess.

## What you're told about

Each service has its own switches.

| Event | When |
|---|---|
| The print needs you | The print paused without you asking. The message says why, such as a spool that ran out or is tangled, a Box that stopped, or a filament change in the print file. |
| The print finished | With how long it took. |
| The print failed or Klipper stopped | With Klipper's reason. Also when a power cut or a Klipper restart ended a print, once the printer is back. |
| The print started, was cancelled, or resumed | Off unless you turn them on. |

Messages carry the [printer's name](valve-oil-ui.md#telling-printers-apart) and are in the language of the [touchscreen](vo-screen.md).

**Send a camera photo** adds a picture from the camera. It's offered only for services that take one, and the picture goes to that service.

## When messages don't arrive

**Settings → Notifications** shows why the last message to a service failed. The printer tries a failed message again for about 20 minutes, so one sent while Wi-Fi was away still arrives. The printer needs to reach the service, so most of them need an internet connection.

If you get two messages for each event, [OctoEverywhere or Obico](addons.md) may be sending its own. Turn the event off in one of them.

## Where your tokens are kept

The address of a service holds its token or password. It stays on the printer, in a file only the printer's own user can read, and Valve Oil UI never shows it again. It isn't in the support bundle. Uninstalling leaves the file, so the services are still set up if you install again. To delete them, remove each service first.
