# Design

## Reading on

A Snapmaker U1 spool carries a MIFARE Classic 1K tag. Each sector's key A is HKDF-SHA256 (RFC 5869) of the tag's first four UID bytes, with the salt `Snapmaker_qwertyuiop[,.;]` and the info `key_a_<sector>`, as the U1's firmware derives it. Its read is the last MIFARE attempt in the read tree, after QIDI's, Creality's, and Bambu Lab's keys, so only a tag none of them open pays for it: seven refused logins before the one that opens, two of QIDI's, two of Creality's with its key as key A and as key B, and three of Bambu Lab's at sector 0, its key twice and the default key. It reads blocks 1, 4, and 5 of sectors 0 and 1, through the block read Bambu Lab's tags use, which now takes the keys and blocks it reads. The write's tag check names it as Snapmaker's and never writes it, and tag reports read its sectors with the key and decode it.

## Decoding

Fields are little-endian. Block 1 is the vendor, ASCII. Block 4 holds the protocol version, the filament's type (1 PLA, 2 PETG, 3 ABS, 4 TPU, 5 PVA), its subtype (1 Basic, 2 Matte, 3 SnapSpeed, 4 Silk, 5 Support, 6 HF, 7 95A, 8 95A HF), and its color count, at most five. Block 5 holds the colors, three bytes each. A type the protocol doesn't define is not a Snapmaker spool, and reads as unknown.

The material is the type and its subtype, `PLA SnapSpeed`, or the type alone for a subtype the protocol doesn't define. The lookup tries the brand's filament of that name, then the brand's plain filament of the type, then Generic's, as for other vendor tags. The brand is the tag's vendor, which is Snapmaker on Snapmaker's own filaments. A Support subtype takes the plain filament of the type as well, since the U1's firmware gives it no settings of its own and no published source says which of Snapmaker's spools carries it. A test checks that every type and subtype the protocol defines finds a Snapmaker filament in the library Valve Oil ships.

The U1 checks an RSA-2048 signature over sectors 0 to 9. A tag that opens with the derived keys is decoded without checking it, since the keys already tie the tag to its UID, as Bambu Lab and Creality tags are decoded without one.

## Filaments

Snapmaker's filaments come from OrcaSlicer's Snapmaker profiles, named `Snapmaker ` and the profile's name, which is the tag's type and subtype where the tag has both (`Snapmaker PLA SnapSpeed`, `Snapmaker TPU 95A HF`). Every other type and subtype finds the brand's plain filament of the type.

The J1 and Dual profiles repeat the single-color ones in everything the catalog reads, the Benchy profile is a tuning of Snapmaker ABS, and `Snapmaker Breakaway Support` is an abstract base, so none is listed. Snapmaker PET and TPE have no filament of their kind in QIDI's list, so they take PETG's and TPU 95A's Box and drying settings.

The generator derives Polymaker ASA from QIDI's newest list on each run. This one gave it QIDI ASA's current drying settings, where the module held an earlier copy's.

## The slot's chip and the write dialog

Valve Oil UI and the VO screen list Snapmaker among the formats they name, so the slot's chip names it, and a refused write gives the same translated sentence as for Creality's tags.

## Spoolman tag scans

A scan names the format `snapmaker`. The scan text that 26.12.21.1 through 26.12.22.4 installed is kept as a generation of its own, and the older generations are cut from it, so an install written by any release upgrades as before.
