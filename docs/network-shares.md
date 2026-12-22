# Network shares

[← Back to the docs](README.md)

Keep your print files in one folder on a server, such as a NAS or a computer, and print them from any printer that has that folder set up. The printer opens the folder over SMB (Windows file sharing, Samba), NFS, or FTP.

Files has a **Share** tab in Valve Oil UI and on the [VO screen](vo-screen.md) once a share is set up. Pick a file there and the printer copies it, then opens the usual print dialog. The print runs from the copy, so it carries on when the server or the network goes away.

The tab isn't there while a print runs or is paused, or during a calibration. A copy under way stops when a print starts.

## Set it up

1. On the server, make a user for the printers that can only read the folder. The printer never writes to it.
2. In Valve Oil UI, open **Settings → Network share** and pick the type.
3. Fill in the server and folder as below, with that user's name and password, and press **Save**. The printer opens the folder before it saves, and says why when it can't.

| Type | Server | Folder | User name and password |
|---|---|---|---|
| SMB | The server's address, such as `192.168.1.20` | The share's name, then any folders in it, such as `prints` or `prints/pla` | The user's. Leave both empty for a share that's open to guests. |
| NFS | The server's address | The exported path, such as `/volume1/prints` | None. See [NFS](#nfs). |
| FTP | The server's address | The folder, such as `/prints`, or empty for the one the server opens on | The user's |

Add the port after a colon when the server uses another one, as in `192.168.1.20:2121`. Use the server's address when its name doesn't work. The printer can't look up names that end in `.local`.

Each printer has its own share settings, and one share. Use SMB if you can choose. FTP sends the password and the files over your network unencrypted, and NFS sends the files that way.

### NFS

An NFS server decides by the printer's address and user ID, not by a password.

- Allow the printers' addresses in the export, read-only.
- The printer reads as user ID 1001. Let that user read the folder and its files, or have the server treat everyone as a user that can (`all_squash` on Linux, or a **Squash** setting on a NAS).

## The copies

Copies go in the `Share` folder among the printer's G-code files, in the same folders as on the share, and stay there after the print. Delete them in Files when you no longer need them. Picking a file that hasn't changed uses the copy that's already there, and picking one that has changed replaces it.

The printer doesn't start a copy that would leave less than 1 GB free.

The tab lists folders and `.gcode`, `.g`, `.gco`, and `.gcode.3mf` files, up to 5000 in a folder.

## When the share doesn't open

| Message | What to check |
|---|---|
| The server doesn't answer | The server is on and the address is right. If the printer and the server are on separate networks or VLANs, the router has to let the printer open connections to the server. Many routers let your computer reach the printer and still block the printer from reaching your computer. |
| The server refused the printer | The user name and password, and that the user may read the folder. For NFS, the export's allowed addresses and the folder's permissions. |
| The server doesn't have this folder or file | The folder's spelling. SMB wants the share's name, not the folder's path on the server. |
| The server stopped answering | The server or the network went away partway. Pick the file again once it's back. |

The printer connects only while you use the tab or save the settings. It gives up on a server that stops answering, closes its connections, and doesn't try again by itself, so a server that's off or stuck doesn't hold up the printer.

## Where the password is kept

The password stays on the printer, in a file only the printer's own user can read, and Valve Oil UI never shows it again. It isn't in the support bundle. Changing the server or the type asks for it again. Uninstalling leaves the file and the copies. To delete the password, press **Remove** in **Settings → Network share** first.
