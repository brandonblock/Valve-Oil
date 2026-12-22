# Fluidd

[← Back to the README](../README.md)

QIDI no longer updates the Fluidd that ships with its printers, version 1.30.5 on the Max 4. The installer serves this project's build of current Fluidd instead, with QIDI's additions plus the QIDI Box card, Box heater control, and Printer screen card.

**For what's in it and how to use it, see [thelegendtubaguy/fluidd](https://github.com/thelegendtubaguy/fluidd).**

## What the installer does

- **Installs the build in `~/vo-fluidd`** and serves it at `http://<your printer's ip>/fluidd/`, instead of QIDI's `~/fluidd`, which is left untouched. The printer's address opens [Valve Oil UI](valve-oil-ui.md), so a bookmark or slicer device tab that opened Fluidd there opens Valve Oil UI. Updates replace the whole build. See [Fluidd and the web server](under-the-hood.md#fluidd-and-the-web-server).
- **Your settings, macros, and dashboard layout carry over,** because both versions keep them in the same place on the printer.
- **To check which one you're using,** look at the footer of any Fluidd page. This project's build reads `fluidd: v` followed by its version, `-vo-`, and a commit ID.
- **After installing,** open Fluidd at `/fluidd/`. Open tabs switch to a new version by themselves after that.

If the installer doesn't recognize QIDI's web server configuration for Fluidd, it leaves it alone and QIDI's Fluidd stays in use, with the fixes earlier versions made to its Box card.

**To undo:** uninstalling switches back to QIDI's Fluidd, at the printer's address, and removes `~/vo-fluidd`. Cards that only this project's Fluidd has go back to their default places on the dashboard.

## Printer screen

The installer adds a small `vo-remote-screen` service that streams the printer's touchscreen to Fluidd's **Printer screen** card, and to Valve Oil UI's [Printer screen](valve-oil-ui.md#printer-screen) window. It does no work until the card is expanded or the window opened. Only devices that can already use Fluidd can see the screen.

If the installer doesn't recognize the printer's web server configuration, the card says the screen is unavailable. Uninstall removes the service.

## Restart the touchscreen app

If the touchscreen freezes, restart the [VO screen](vo-screen.md), the app on it. In Valve Oil UI's [SSH console](valve-oil-ui.md#ssh-console), or over SSH, run:

```bash
sudo systemctl restart vo-screen
```

A print carries on while it restarts. On the Q2, leave out `sudo` ([why](install.md#the-qidi-password)). Restarting the printer works too, once no print is running. When the touchscreen says **The VO screen stopped**, use [**Try again**](vo-screen.md#if-the-vo-screen-keeps-stopping) in Valve Oil UI instead.

`qidi-client`, in Fluidd's power menu and Valve Oil UI's services list, is QIDI's touchscreen app. It doesn't run while Valve Oil is installed, and its **Start** and **Restart** do nothing.

## Add-ons

Fluidd's **Settings** has an **Add-ons** section for installing optional programs such as OctoEverywhere, Obico, Tailscale, and ZeroTier. See [Add-ons](addons.md).
