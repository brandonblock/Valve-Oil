# Vendored client libraries

Unchanged files from two projects by the same author, both LGPL 2.1 or later (each folder's `COPYING`). `build.rs` compiles them into `vo-share`.

| Folder | Release | Commit |
|---|---|---|
| `libsmb2/` | [sahlberg/libsmb2](https://github.com/sahlberg/libsmb2) `libsmb2-7.0.0` | `62a861a043fadb69ee375464efb17e94099f8f76` |
| `libnfs/` | [sahlberg/libnfs](https://github.com/sahlberg/libnfs) `libnfs-8.1.0` | `5c48d277783073a1be5aa3ce8ff1ca9a690c20a0` |

Only the client libraries' sources and headers are here. To update one, copy the same files from its new release, change the row above, and run `scripts/check_shares.py`.
