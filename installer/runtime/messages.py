CHECKING_FIRMWARE_VERSION = "checking firmware version"
CHECKING_PACKAGE_VERSION = "checking package version"
PERFORMING_PREFLIGHT_CHECKS = "performing preflight checks"
CREATING_BACKUP = "creating backup"
INSTALLING = "installing"
CHECKING_INSTALLED_PACKAGE = "checking installed package"
PERFORMING_UNINSTALL_PREFLIGHT_CHECKS = "performing uninstall preflight checks"
UNINSTALLING = "uninstalling"

QIDI_APP_NOT_STARTED = ("QIDI's touchscreen app could not be started: {reason} Start it with: "
                        "sudo systemctl start qidi-client.service")
# An install or update on a printer where an earlier release kept QIDI's app on the touchscreen.
VO_SCREEN_REPLACES_QIDI_APP = ("The touchscreen shows the VO screen now. QIDI's touchscreen app comes back only if "
                               "Valve Oil is uninstalled.")
# An install or update on a touchscreen the VO screen can't draw on (vo_screen_service.unsupported_reason).
VO_SCREEN_UNSUPPORTED_PANEL = ("Valve Oil can't be installed on this printer, because {reason}. Valve Oil's touchscreen "
                               "app is the only one it runs. Nothing was changed.")
VO_SCREEN_RETRIED = "The touchscreen shows the VO screen."
VO_SCREEN_RETRY_FELL_BACK = "The VO screen didn't start, and the touchscreen shows the fallback screen."
VO_SCREEN_RETRY_REFUSED = "The VO screen wasn't started again: {reasons}."
VO_SCREEN_RETRY_FAILED = "The VO screen couldn't be started again: {reason}"
VO_SCREEN_RETRY_BLOCKERS = {
    "printing": "a print is running, paused, or starting",
    "printer_state_unknown": "the printer's state can't be read",
    "installer_busy": "another installer run is in progress",
    "firmware_update_pending": "a QIDI firmware update is pending",
    "recovery_required": "an unfinished installer or board operation needs recovery first",
    "vo_screen_unavailable": "the VO screen isn't installed on this printer yet",
}
SYSTEM_CHANGES_APPLYING = "Applying system changes. This can take a few minutes."
SYSTEM_CHANGES_RESTORING = "Restoring system changes. This can take a few minutes."
SYSTEM_OPTIMIZATIONS_FAILED = "System optimizations were not fully applied."
# An install or update whose system changes failed puts its Klipper files and configuration back with them.
SYSTEM_CHANGES_FAILED_PUT_BACK = "The system changes failed, so everything this run changed was put back as it was before it."
SYSTEM_RESTORE_PROMPT = "Would you like to restore system settings changed by Valve Oil?"
SYSTEM_RESTORE_PROMPT_INSTRUCTION = "Type Y/YES to restore DNS, APT, service, and qidiclient system changes, or N/NO to skip."
SYSTEM_RESTORE_SKIPPED = "System setting restore skipped."
SYSTEM_RESTORE_COMPLETE = "System settings restored."
SYSTEM_RESTORE_FAILED = "Could not restore system settings."
# restore.sh with a backup another build of Valve Oil made (restore_helper._install_over_restored).
RESTORE_INSTALLING = ("The backup holds Valve Oil {backup}'s configuration, and Valve Oil {installed} is installed. "
                      "Installing {installed} over it, as an update would, keeping the backup's settings.")
RESTORE_INSTALLING_SAME_VERSION = ("The backup holds another build of Valve Oil {version}'s configuration. Installing the "
                                   "installed build over it, as an update would, keeping the backup's settings.")
RESTORE_INSTALL_FAILED = ("The backup was restored, but installing Valve Oil over it did not finish. Run ./install.sh "
                          "to finish it.")
HOST_REBOOT_BOOT_ID_FAILED = "Could not read the host boot ID."
HOST_REBOOT_MARKER_INVALID = "The pending host reboot marker is invalid."
HOST_REBOOT_PROMPT = "Schedule a printer host OS reboot to verify the Rockchip repair?"
HOST_REBOOT_PROMPT_INSTRUCTION = "Enter Y or N. If accepted while idle, shutdown begins about 10 seconds after scheduling."
HOST_REBOOT_PENDING = "Host reboot remains pending."
HOST_REBOOT_DEFERRED_ACTIVE_PRINT = "Host reboot deferred because a print is active or paused, or a heater is on."
HOST_REBOOT_DEFERRED_UNKNOWN_STATE = "Host reboot deferred because printer state could not be verified."
HOST_REBOOT_HELD_UNFINISHED = "The printer was not restarted: {reason}. Fix that, then run the installer again; it restarts the printer once Klipper is ready."
HOST_REBOOT_HELD_RESTART_PENDING = "Klipper hasn't restarted onto the installed files yet"
HOST_REBOOT_DEFERRED_KLIPPER_BUSY = "Host reboot deferred until Klipper has been idle for 10 minutes with every heater off."
HOST_REBOOT_SCHEDULE_FAILED = "Host reboot could not be scheduled; it remains pending."
HOST_REBOOT_SCHEDULED = "Host OS reboot scheduled. Shutdown will begin in about 5 seconds."
HOST_REBOOT_FOLLOWUP_FAILED = "Automatic host reboot follow-up could not be armed; the reboot remains pending."
HOST_REBOOT_FOLLOWUP_ARMED = "Automatic host reboot follow-up armed."
HOST_REBOOT_POSTFLIGHT_FAILED = "Host reboot completed, but Rockchip postflight verification failed."
HOST_REBOOT_CURRENT_STATE_FAILED = "Host reboot remains pending because the Rockchip repair no longer passes postflight verification."
HOST_REBOOT_VERIFIED = "Host reboot and Rockchip repair verified."
REBOOT_RECOMMENDED = "Reboot the printer when it's idle, so it starts with zram swap, the CPU governor, and service priorities: sudo reboot"
# Without sudo, which the Q2's user may not run: QIDI's firmware lets the printer's user reboot through systemd.
REBOOT_RECOMMENDED_WITHOUT_ZRAM = "Reboot the printer when it's idle, so it starts with the CPU governor and service priorities: systemctl reboot"
REBOOT_SCHEDULED = "Printer reboot scheduled. It begins in about 10 seconds."


AUTO_UPDATE_PROMPT = "Would you like to turn on automatic updates?"
AUTO_UPDATE_PROMPT_INSTRUCTION = "Type Y/YES to turn them on, or N/NO to leave them off. The hourly update check runs either way; with them on, it installs Valve Oil releases, QIDI firmware updates, and board firmware while the printer is idle."
AUTO_UPDATE_NOT_ENABLED = "Automatic updates are off. Turn them on later with ./auto-update.sh --enable."
AUTO_UPDATE_SUDO_INITIAL_FAILED = "Initial sudo authentication failed."
AUTO_UPDATE_SUDO_PASSWORD_PROMPT = "Enter sudo password to continue:"
AUTO_UPDATE_ON = "Automatic updates are on: the hourly update check installs Valve Oil releases, QIDI firmware updates, and board firmware while the printer is idle."
AUTO_UPDATE_OFF = "Automatic updates are off: the hourly update check only shows what is waiting, in Fluidd, Valve Oil UI, and the printer warnings. Run ./install.sh to install it."
AUTO_UPDATE_NOT_SCHEDULED = "The update check isn't scheduled on this printer yet; the next install (./install.sh) schedules it."
AUTO_UPDATE_NOT_INSTALLED = "Update check: Valve Oil is not installed, so there is nothing to check."
AUTO_UPDATE_CHECKED_NOT_ENROLLED = "Update check: automatic updates are off, so nothing was installed; what is waiting is shown in Fluidd, Valve Oil UI, and the printer warnings."
AUTO_UPDATE_CHECKED_ONLY = "Update check: checked only, so nothing was installed; automatic updates install what is waiting at their next run."
# QIDI's update folder lost its firmware manifest, as QIDI's Offline Update leaves it, and Valve Oil couldn't put it back.
UPDATE_FOLDER_MISSING = ("QIDI's update folder, {folder}, is empty, and Valve Oil couldn't put QIDI's files for the "
                         "{printer}'s firmware {version} back. Connect the printer to the internet and try again, or "
                         "download QIDI firmware {version} from {url} and unzip it into {folder}.")
UPDATE_FOLDER_MISSING_UNSUPPORTED = ("QIDI's update folder, {folder}, is empty, and this Valve Oil has no copy of QIDI's "
                                     "files for the {printer}'s firmware {version}. Download QIDI firmware {version} "
                                     "from {url} and unzip it into {folder}. A newer Valve Oil may support it.")
UPDATE_FOLDER_MISSING_UNKNOWN = ("QIDI's update folder, {folder}, is empty, and QIDI's system package doesn't say which "
                                 "firmware the printer runs. Download the printer's QIDI firmware from {url} and unzip it "
                                 "into {folder}.")
AUTO_UPDATE_STATE_UNREADABLE = "Valve Oil's installed state or the printer's firmware could not be read."
AUTO_UPDATE_DISABLE_FAILED = "The update check's units could not be removed."
AUTO_UPDATE_ALREADY_CURRENT = "Auto-update check: already current."
AUTO_UPDATE_AVAILABLE = "Auto-update check: update available; running installer."
AUTO_UPDATE_RECONCILING = "Auto-update check: Valve Oil's installation requires reconciliation; running installer."
AUTO_UPDATE_COMPLETE = "Auto-update complete."
AUTO_UPDATE_SKIPPED_ANOTHER_RUN = ("Update check skipped because another installer run or a calibration is in progress; "
                                   "the next check runs after it.")
AUTO_UPDATE_SKIPPED_ACTIVE_PRINT = ("Auto-update skipped because a print is active or paused, a heater is on, or Klipper is "
                                    "running a command, such as a calibration.")
AUTO_UPDATE_SKIPPED_OUTSIDE_WINDOW = "Auto-update waits for the update window, {window}."
AUTO_UPDATE_SKIPPED_UNKNOWN_STATE = "Auto-update skipped because printer state could not be determined."
AUTO_UPDATE_REPAIRING = "Auto-update check: the last update didn't finish and Klipper is halted on an error; installing it once more."
AUTO_UPDATE_SKIPPED_KLIPPER_NOT_READY = "Auto-update skipped because Klipper isn't ready. Fix the error Fluidd shows, or run the Valve Oil installer."
AUTO_UPDATE_SKIPPED_CHECKSUM_UNAVAILABLE = "Auto-update skipped because the latest release checksum could not be fetched."
AUTO_UPDATE_SUDO_MISSING = "sudo is not available."
AUTO_UPDATE_SUDO_FAILED = "sudo authentication failed."
# A printer whose user sudoers refuses (the Q2), where privileged steps go through QIDI's second account.
SUDO_SECOND_ACCOUNT_INITIAL_FAILED = "Initial sudo authentication through the {account} account failed."
SUDO_SECOND_ACCOUNT_PROMPT = "Enter the password of the {account} account to continue:"
SUDO_SECOND_ACCOUNT_FAILED = "sudo authentication through the {account} account failed."
ADDON_SUDO_SECOND_ACCOUNT_FAILED = ("sudo through the {account} account didn't accept its password. Run {command} over "
                                    "SSH and enter the {account} account's password there.")
SUDO_SECOND_ACCOUNT_REFUSED = "sudo authentication failed: neither the printer's user nor the {account} account may run sudo."
SUDO_SECOND_ACCOUNT_SHELL = ("sudo authentication failed: the printer's user may not run sudo, and the {account} "
                             "account's login shell, {shell}, can't run Valve Oil's commands.")
AUTO_UPDATE_CHECKSUM_FETCH_FAILED = "Could not fetch latest release checksum."
AUTO_UPDATE_CHECKSUM_INVALID = "Latest release checksum was invalid."
AUTO_UPDATE_INSTALLER_FETCH_FAILED = "Could not fetch latest installer."
AUTO_UPDATE_INSTALLER_FAILED = "Latest installer failed."
# The kernel's out-of-memory killer stopped something while the installer an update started was running.
AUTO_UPDATE_OUT_OF_MEMORY = ("The printer ran out of memory, so the update stopped before it finished. Restart the "
                             "printer, then update again.")
AUTO_UPDATE_OLDER_RELEASE = "The downloaded Valve Oil {version} is older than the installed {installed}, so it wasn't installed."
# The result an install that finishes records in place of an update that failed or stopped before it.
INSTALL_SUPERSEDED_UPDATE = "Valve Oil {version} is installed."

COULD_NOT_DETECT_FIRMWARE_VERSION = "Could not detect firmware version."
YOUR_FIRMWARE_VERSION_IS_NOT_SUPPORTED = "Your firmware version is not supported."
# A printer this release knows, on a QIDI firmware it doesn't list (firmware.unsupported_firmware_message).
PRINTER_FIRMWARE_NOT_SUPPORTED = "This {printer} runs QIDI firmware {version}. Valve Oil {release} supports {supported} on it."
UPDATE_QIDI_FIRMWARE_FIRST = ("Update the printer to QIDI firmware {target} with QIDI's update on its touchscreen first, "
                              "then install Valve Oil again.")
NEWER_RELEASE_MAY_SUPPORT_FIRMWARE = "A newer Valve Oil release may support {version}."
COULD_NOT_VALIDATE_PREVIOUS_PACKAGE_VERSION = "Could not validate previous package version."
CANNOT_CONTINUE_MISSING_THINGS = "Cannot continue because you're missing these things."
COULD_NOT_DETERMINE_PRINTER_STATE = "Could not determine printer state."
CANNOT_CONTINUE_ACTIVE_PRINT = "Cannot continue while a print is active or paused."
REFUSED_DURING_PRINT = "A print is running or paused, so this was not done: {action}."
CANNOT_CONTINUE_HEATER_ON = "Cannot continue while a heater is on. Turn the heaters off, then try again."
CANNOT_CONTINUE_COMMAND_RUNNING = ("Cannot continue while Klipper is running a command, such as a calibration. Wait until it "
                                   "has finished, then try again.")
KLIPPER_BUSY = "Klipper has not been idle long enough."
NOT_ENOUGH_FREE_SPACE = "There is not enough free space to continue."
NOT_ENOUGH_MEMORY = ("The printer has {free} MB of memory free, and an install needs {required} MB. Restart the printer, "
                     "then try again.")
COULD_NOT_VALIDATE_INSTALLED_PACKAGE_STATE = "Could not validate installed package state."
PREVIOUS_RECOVERY_DID_NOT_COMPLETE = "Previous recovery did not complete. Restore from backup before continuing."

INSTALLED = "Installed."
UNINSTALLED = "Uninstalled."
NOTHING_TO_UNINSTALL = "Nothing to uninstall."
SAVED_VARIABLES_PUT_BACK = "Put back saved variables a power cut took from saved_variables.cfg."
UNINSTALL_HOST_ONLY = "Valve Oil's configuration is already gone. The uninstall undoes its changes to the rest of the printer."
SAVED_VARIABLE_CHECK_DEFERRED_KLIPPER_HALTED = "Klipper isn't running normally. Saved settings from the last install will be checked after Klipper restarts."
INSTALLING_WHILE_KLIPPER_HALTED = "Klipper isn't running normally. Installing Valve Oil's files and Klipper first; nothing is kept unless Klipper starts with them."
KLIPPER_TREE_REFUSED = "{reason} Valve Oil runs only its own Klipper, so nothing was installed."
QIDI_KLIPPER_CHOICE_DROPPED = "QIDI's Klipper is no longer a choice. Valve Oil's Klipper runs from the next Klipper start."
RESTARTING_HALTED_KLIPPER = "Restarting the Klipper service to clear the error. Please wait..."
HALTED_KLIPPER_DID_NOT_START = "Klipper still did not start with Valve Oil's files, so they were put back and nothing else was changed. Check the error in Fluidd, fix it, then run the installer again."
NEW_INSTALL_KLIPPER_NOT_READY = "{detail}, so nothing was installed. Valve Oil installs only on a printer that works on QIDI's firmware: fix the error Fluidd or the touchscreen shows, then run the installer again."
KLIPPER_SERVICE_RESTART_DEFERRED_ACTIVE_PRINT = ("Klipper service restart remains pending because a print is active or paused, a "
                                                 "heater is on, or Klipper is running a command.")
KLIPPER_SERVICE_RESTART_DEFERRED_UNKNOWN_STATE = "Klipper service restart remains pending because printer state could not be verified."
KLIPPER_SERVICE_RESTARTING = "Restarting the Klipper service. Please wait..."
KLIPPER_SERVICE_RESTARTED = "Klipper service process restarted and verified."
KLIPPER_SERVICE_RESTART_FAILED = "Klipper service restart could not be verified. The activation marker remains; restart Klipper service manually, then retry the installer."

LEGACY_MANUAL_INSTALL_PROMPT = "Legacy manually-copied Valve Oil configs were detected. Continue by rolling stock-managed configs back to QIDI stock first?"
LEGACY_MANUAL_INSTALL_PROMPT_INSTRUCTION = "Type Y/YES to back up the current config directory, restore the bundled QIDI stock snapshot, restart qidi-client.service, and continue installation, or N/NO to cancel. Stock-managed config files will be overwritten; MCU_ID.cfg, box.cfg, fluidd.cfg, and saved_variables.cfg are preserved."
LEGACY_MANUAL_INSTALL_CANCELLED = "Legacy config rollback declined. Installation cancelled."
LEGACY_MANUAL_INSTALL_BACKUP_CREATED = "Legacy manual config backup:"
LEGACY_MANUAL_INSTALL_RESET_COMPLETE = "Legacy manual configs reset to stock."
LEGACY_MANUAL_INSTALL_DRY_RUN = "Legacy manually-copied Valve Oil configs detected; dry-run would ask before restoring stock-managed configs."
LEGACY_MANUAL_QIDICLIENT_RESTARTED = "qidi-client.service restarted after stock config reset."
LEGACY_MANUAL_QIDICLIENT_RESTART_FAILED = "Could not restart qidi-client.service after stock config reset."
ENABLE_QIDI_BOX_ENABLED = "QIDI Box support enabled in saved_variables.cfg."
SAVED_VARIABLES_CHANGED_SINCE_INSTALL = "Settings the last install saved in Klipper have changed since then, on the touchscreen, in a macro, or by Klipper; they were left as they are."
SAVED_VARIABLE_WAITING_FOR_KLIPPER = "Klipper is still running its start-up commands, such as QIDI's Box check and RFID read; waiting for it to save Valve Oil's settings (up to 10 minutes)."
FILAMENT_RETENTION_DEFAULT_ENABLED = "End-of-print QIDI Box filament retention enabled in saved_variables.cfg."
PROBE_OFFSET_RESET = ("WARNING: The probe's Z offset was {old:.3f} mm and is now QIDI's {stock:.3f} mm, so prints come out "
                      "{shift:.3f} mm {direction} the bed than before. Set the Z offset only with the print Z offset from now "
                      "on. Prints won't start until you acknowledge this in Valve Oil UI, on the VO screen, or in Fluidd.")
BOX_MOTION_DEFAULTS_SAVED = "QIDI Box load and unload motion defaults saved in saved_variables.cfg."
BOX_MOTION_PREVIOUS_DEFAULTS_UPDATED = "QIDI Box load and unload settings still at earlier defaults updated to the current defaults."
REQUIRED_TOOL_SLOT_MAPPINGS_WRITTEN = "Added {count} missing QIDI Box tool-slot mapping(s) to saved_variables.cfg."
REQUIRED_TOOL_SLOT_RECONCILED = "QIDI Box count changed to {box_count}; added {count} missing tool-slot mapping(s) to saved_variables.cfg."
REQUIRED_TOOL_SLOT_RECONCILE_SKIPPED_ACTIVE_PRINT = "QIDI Box tool-slot reconcile skipped because the printer is busy."
REQUIRED_TOOL_SLOT_RECONCILE_SKIPPED_UNKNOWN_STATE = "QIDI Box tool-slot reconcile skipped because Klipper printer state is unavailable."
UNINSTALL_CONFIRMATION_PROMPT = "Are you sure you want to uninstall?"
UNINSTALL_CONFIRMATION_INSTRUCTION = "Type Y/YES to continue or N/NO to cancel."
UNINSTALL_CANCELLED = "Uninstall cancelled."
COMMUNITY_PRINTER_NOTICE = "The {printer} is a community-supported printer, not an officially supported one. Releases may ship without being tested on it, so a release can reach it with problems the officially supported printers don't have. Please report what you find: https://github.com/thelegendtubaguy/valve-oil/issues"
COMMUNITY_PRINTER_SUMMARY = "Community-supported, releases may ship untested"
INSTALL_SUMMARY_HEADER = "Ready to install:"
INSTALL_SUMMARY_PROMPT = "Install now?"
INSTALL_SUMMARY_PROMPT_INSTRUCTION = "Type Y/YES to install. Nothing needs you after this until it finishes. Type N/NO to quit without changing anything."
INSTALL_SUMMARY_DECLINED = "Nothing was changed."
UNINSTALL_REBOOT_PROMPT = "Restart the printer at the end if the restored system changes need it?"
UNINSTALL_REBOOT_PROMPT_INSTRUCTION = "Type Y/YES to restart it about 10 seconds after the uninstall, once the printer is idle, or N/NO to restart it yourself later."
RESTART_KLIPPER_SKIPPED_BUSY = ("Klipper was not restarted because a print is active or paused, a heater is on, or Klipper is "
                                "running a command. Restart Klipper to apply changes.")
COULD_NOT_RESTART_KLIPPER = "Could not restart Klipper automatically. Restart Klipper to apply changes."

USER_MODIFIED_PATCH_TARGETS = "User-modified patch targets:"
MANAGED_TREE_DRIFT_OVERWRITTEN = "Managed tree drift overwritten:"
MANAGED_TREE_DRIFT = "Managed tree drift:"

INTERRUPTED = "Interrupted. No further installer actions will run."
OWNERSHIP_REPAIRED = "Gave {count} installer files and folders back to {user}; an earlier run with sudo had left them owned by root."
OWNERSHIP_REPAIR_FAILED = "Some installer files are owned by root after an earlier run with sudo, and sudo could not give them back to {user}."
SYSTEM_PENDING_ROLLBACK_FINISHED = "Finished rolling back system optimizations an earlier run left partly applied."
SYSTEM_PENDING_ROLLBACK_CAUSE = "That run's system optimizations failed with: {failure}"
UNINSTALL_FOUND_UNFINISHED_INSTALL = "An earlier install stopped before it finished, so there is no record of what to undo yet. Run the installer again to finish it, then uninstall."
SYSTEM_PENDING_ROLLBACK_SET_ASIDE = "An earlier run left system changes partly applied and they could not be rolled back ({reason}); they were left as they are, and the record of them was kept as {path}."


def klipper_not_ready(state: str, state_message: str = "") -> str:
    """Klipper's state, with its own first line of explanation when it gives one (such as a config error)."""
    first = next((line.strip() for line in (state_message or "").splitlines() if line.strip()), "")
    return f"Klipper isn't ready ({state}: {first})" if first else f"Klipper isn't ready ({state})"
# The files the printer needs to start (boot_path.py).
HOST_REBOOT_REFUSED_BOOT_FILES = "The printer was not restarted, because it wouldn't start again: {detail}. Run the installer, which repairs this, or follow {doc}"
BOOT_FILES_UNREPAIRABLE = "Nothing was installed, because the printer wouldn't start again after its next restart: {detail}. Don't restart or switch off the printer; follow {doc}"
BOOT_FILES_REPAIR_FAILED = "Repairing the files the printer starts from failed at `{command}`. Don't restart or switch off the printer; follow {doc}"
BOOT_FILES_WOULD_REPAIR = "Would repair the files the printer starts from: {detail}."
BOOT_FILES_REPAIRED = "Repaired {name}, so the printer can start again. It links to {target} again{moved}."
DOSFSTOOLS_INSTALLED = "Installed QIDI's dosfstools package, so the touchscreen's Format External Storage no longer replaces /sbin."
DOSFSTOOLS_WOULD_INSTALL = "Would install QIDI's dosfstools package, so the touchscreen's Format External Storage doesn't replace /sbin."
DOSFSTOOLS_NOT_INSTALLED = "QIDI's dosfstools package could not be installed. Don't use Format External Storage on the touchscreen. On this printer it breaks the files the printer starts from."
