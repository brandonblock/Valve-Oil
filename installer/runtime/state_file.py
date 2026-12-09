"""Valve Oil's installed state: the record of what an install changed, which update, uninstall, and restore read.

The record is `config/vo_state.json` (installer/package.yaml `state.record_file`), written as indented JSON. Releases
before 26.12.06.1 read and write `config/vo_state.yaml` instead, with their own pure-Python YAML parser, so every write
puts the same JSON text there first. JSON is YAML, so they read it, as long as the text keeps to what their parser
reads back unchanged (render_state). A release that writes `vo_state.yaml` itself, after a downgrade, leaves
`vo_state.json` behind unchanged, so where the two differ `vo_state.yaml` is the newer one. It also decides whether
there is a state at all. Earlier releases' uninstall removes only `vo_state.yaml`, so `vo_state.json` without it is left
over and means nothing (choose_state_text). A later release may write a pointer there instead of a copy
(POINTER_SCHEMA_VERSION), which this release follows to `vo_state.json`.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

import yaml

from .fs_atomic import atomic_delete, atomic_write_text
from .models import (
    InstalledState,
    ManagedTreeFileRecord,
    ManagedTreeState,
    PatchLedgerEntry,
    SourcePatchState,
)


class StateValidationError(ValueError):
    pass


# Host operations whose files moved to package-owned management. Their old
# ledger records are dropped so restoration never acts on those files.
RETIRED_SYSTEM_OPERATIONS = frozenset({
    # The probe signal helper is now a package-owned Klipper extra module.
    "klipper_probe_signal_test",
})

RECORD_FILE = "config/vo_state.json"
# The copy releases before 26.12.06.1 read and write, which also decides whether there is a state (choose_state_text).
COPY_FILE = "config/vo_state.yaml"
STATE_MODE = 0o600
# What a later release may write to the copy in place of the whole state: {"schema_version": 2, "record_file":
# "config/vo_state.json"}. Releases before 26.12.06.1 refuse it as an unknown schema_version; this one reads the record.
POINTER_SCHEMA_VERSION = 2
_POINTER_MAX_BYTES = 4096
# Characters the earlier releases' YAML parser refuses or changes inside a double-quoted string, and JSON can escape:
# C1 controls and DEL (refused), NEL and the Unicode line and paragraph separators (read as line breaks), and the two
# noncharacters U+FFFE and U+FFFF (refused).
_YAML_UNSAFE = re.compile("[\x7f-\x9f\u2028\u2029\ufffe\uffff]")
# That parser reads a key only when its quoted text is at most this many characters.
_YAML_MAX_KEY = 1024


def state_paths(path: Path) -> tuple[Path, Path]:
    """The record and its copy for a state path under either name."""
    return path.with_suffix(".json"), path.with_suffix(".yaml")


def copy_path(path: Path) -> Path:
    return state_paths(path)[1]


def state_present(path: Path) -> bool:
    """Whether there is an installed state, which is whether its YAML copy is there. Every release writes and removes
    that one."""
    return copy_path(path).exists()


def choose_state_text(record: bytes | None, copy: bytes | None) -> bytes | None:
    """Which of the record's and the copy's contents is the installed state, or None when there is none.

    The copy decides. Without it there is no state, and where it differs from the record, a release that knows only the
    copy wrote it last (or this release stopped between writing the copy and the record). A pointer in the copy names the
    record. The same rule reads the live files, a backup, and a snapshot."""
    if copy is None:
        return None
    if record is not None and (record == copy or _is_pointer(copy)):
        return record
    return copy


def _is_pointer(data: bytes) -> bool:
    if len(data) > _POINTER_MAX_BYTES:
        return False
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return False
    return (isinstance(raw, dict) and raw.get("schema_version") == POINTER_SCHEMA_VERSION
            and raw.get("record_file") == RECORD_FILE)


def parse_state_text(data: bytes | str) -> Any:
    """The state document in `data`: JSON, or the YAML that releases before 26.12.06.1 wrote. Raises ValueError or
    yaml.YAMLError when it is neither."""
    text = data.decode("utf-8") if isinstance(data, bytes) else data
    try:
        return json.loads(text)
    except ValueError:
        return yaml.safe_load(text)


def snapshot_state(snapshot: Mapping[str, Any]) -> bytes | None:
    """The installed state in a config snapshot or backup, keyed by printer_data-relative path, by choose_state_text."""
    record, copy = snapshot.get(RECORD_FILE), snapshot.get(COPY_FILE)
    return choose_state_text(record if isinstance(record, bytes) else None, copy if isinstance(copy, bytes) else None)


def read_state_bytes(path: Path) -> bytes | None:
    """The installed state's bytes as they are on disk, by choose_state_text, or None when there is none."""
    record_path, copy_path_ = state_paths(path)
    return choose_state_text(_read(record_path), _read(copy_path_))


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _signature(path: Path) -> tuple[int, ...] | None:
    try:
        stat = os.stat(path)
    except FileNotFoundError:
        return None
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


# One run reads the state several times (the update check four or five). Each read is the JSON text kept here while
# neither file has changed; every writer replaces a file by renaming over it, which changes its signature. Kept as
# text, so each reader gets its own objects.
_LOADED: dict[str, tuple[tuple, str | None]] = {}


def read_state_text(path: Path) -> str | None:
    """The installed state's text as JSON, or None when there is none (choose_state_text). Raises OSError when a file
    can't be read and StateValidationError when the state isn't JSON or YAML."""
    record_path, copy_path_ = state_paths(path)
    key = str(record_path)
    signature = (_signature(record_path), _signature(copy_path_))
    cached = _LOADED.get(key)
    if cached is not None and cached[0] == signature:
        return cached[1]
    chosen = choose_state_text(_read(record_path), _read(copy_path_))
    if chosen is None:
        text = None
    else:
        try:
            text = chosen.decode("utf-8")
            json.loads(text)
        except UnicodeDecodeError as exc:
            raise StateValidationError(f"Could not parse state file: {copy_path_}") from exc
        except ValueError:
            # Written by a release before 26.12.06.1, in YAML.
            try:
                raw = yaml.safe_load(text)
            except yaml.YAMLError as exc:
                raise StateValidationError(f"Could not parse state file: {copy_path_}") from exc
            try:
                text = json.dumps(raw, ensure_ascii=False)
            except (TypeError, ValueError):
                raise StateValidationError(f"Could not parse state file: {copy_path_}")
    _LOADED[key] = (signature, text)
    return text


def load_state_document(path: Path) -> Any:
    """The installed state's document, a fresh object each call, or None when there is none."""
    try:
        text = read_state_text(path)
    except OSError as exc:
        raise StateValidationError(f"Could not read state file: {path}") from exc
    return None if text is None else json.loads(text)


def load_installed_state(path: Path) -> InstalledState:
    raw = load_state_document(path)
    if raw is None:
        raise StateValidationError(f"Could not read state file: {path}")
    return parse_installed_state(raw)


def parse_installed_state(raw: Any) -> InstalledState:
    if not isinstance(raw, dict):
        raise StateValidationError("State file root must be a mapping.")
    if raw.get("schema_version") != 1:
        raise StateValidationError("State file schema_version must be 1.")
    package, runtime, backup, managed_tree = (
        _require_mapping(raw, key) for key in ("package", "runtime", "backup", "managed_tree")
    )
    files_raw = managed_tree.get("files")
    if not isinstance(files_raw, list):
        raise StateValidationError("managed_tree.files must be a list.")
    tree_files = tuple(ManagedTreeFileRecord(
        path=_validate_config_path(_require_str(item, "path")), sha256=_sha256(item, "sha256")
    ) for item in _mapping_list(files_raw, "managed_tree.files"))
    ledger_raw = raw.get("patch_ledger")
    if not isinstance(ledger_raw, list):
        raise StateValidationError("patch_ledger must be a list.")
    patch_ledger = []
    for item in _mapping_list(ledger_raw, "patch_ledger"):
        result = _require_str(item, "install_result")
        if result not in {"applied", "noop_desired", "user_modified"}:
            raise StateValidationError("Unsupported patch install_result.")
        patch_ledger.append(PatchLedgerEntry(
            id=_require_str(item, "id"), file=_validate_config_path(_require_str(item, "file")),
            section=_require_str(item, "section"), option=_require_str(item, "option"),
            expected=_require_str(item, "expected"), desired=_require_str(item, "desired"), install_result=result,
        ))
    source_patches = _parse_source_patches(raw.get("source_patches", []))
    system_ledger = raw.get("system_ledger")
    if system_ledger is not None and not isinstance(system_ledger, dict):
        raise StateValidationError("system_ledger must be a mapping when present.")
    if system_ledger is not None:
        system_ledger = _without_retired_operations(system_ledger)
    return InstalledState(
        schema_version=1, package_id=_current_package_id(_require_str(package, "id")),
        package_version=_require_str(package, "version"),
        runtime_firmware=_require_str(runtime, "firmware"), backup_label=_require_str(backup, "label"),
        installed_at=_require_str(raw, "installed_at"),
        managed_tree=ManagedTreeState(root=_validate_config_path(_require_str(managed_tree, "root")), files=tree_files),
        patch_ledger=tuple(patch_ledger), source_patches=source_patches, system_ledger=system_ledger,
    )


def _without_retired_operations(ledger: dict[str, Any]) -> dict[str, Any]:
    result = dict(ledger)
    for field in ("restore_preimages", "outcomes", "committed_transactions"):
        records = result.get(field)
        if isinstance(records, dict):
            result[field] = {
                key: value for key, value in records.items()
                if key not in RETIRED_SYSTEM_OPERATIONS
            }
    actions = result.get("actions")
    if isinstance(actions, list):
        result["actions"] = [
            action for action in actions
            if not (isinstance(action, dict) and action.get("id") in RETIRED_SYSTEM_OPERATIONS)
        ]
    return result


def _parse_source_patches(raw: Any) -> tuple[SourcePatchState, ...]:
    if not isinstance(raw, list):
        raise StateValidationError("source_patches must be a list when present.")
    result = []
    ids: set[str] = set()
    destinations: set[str] = set()
    for item in _mapping_list(raw, "source_patches"):
        patch_id = _require_str(item, "id")
        destination = _validate_source_destination(_require_str(item, "destination"))
        if patch_id in ids or destination in destinations:
            raise StateValidationError("source_patches IDs and destinations must be unique.")
        ids.add(patch_id); destinations.add(destination)
        original_sha = _sha256(item, "original_sha256")
        desired_sha = _sha256(item, "desired_sha256")
        encoded = _require_str(item, "original_bytes")
        try:
            original_bytes = base64.b64decode(encoded.encode("ascii"), validate=True)
        except (ValueError, UnicodeEncodeError, binascii.Error) as exc:
            raise StateValidationError("source_patches original_bytes must be strict base64.") from exc
        if hashlib.sha256(original_bytes).hexdigest() != original_sha:
            raise StateValidationError("source_patches original bytes do not match original_sha256.")
        mode = item.get("original_mode")
        if isinstance(mode, bool) or not isinstance(mode, int) or not 0 <= mode <= 0o777:
            raise StateValidationError("source_patches original_mode must be an integer from 0000 through 0777.")
        install_result = _require_str(item, "install_result")
        if install_result not in {"applied", "noop_desired", "prior_managed"}:
            raise StateValidationError("Unsupported source patch install_result.")
        result.append(SourcePatchState(
            id=patch_id, destination=destination, firmware=_require_str(item, "firmware"),
            original_sha256=original_sha, desired_sha256=desired_sha, original_mode=mode,
            original_bytes=original_bytes, install_result=install_result,
        ))
    return tuple(result)


def write_installed_state(path: Path, state: InstalledState) -> bool:
    """Write the state to its YAML copy and then its record, each atomically, unless both already hold it. Returns
    whether anything was written."""
    document: dict[str, Any] = {
        "schema_version": 1, "package": {"id": state.package_id, "version": state.package_version},
        "runtime": {"firmware": state.runtime_firmware}, "backup": {"label": state.backup_label},
        "installed_at": state.installed_at,
        "managed_tree": {"root": state.managed_tree.root, "files": [item.__dict__ for item in state.managed_tree.files]},
        "patch_ledger": [entry.__dict__ for entry in state.patch_ledger],
    }
    if state.source_patches:
        document["source_patches"] = [{
            "id": item.id, "destination": item.destination, "firmware": item.firmware,
            "original_sha256": item.original_sha256, "desired_sha256": item.desired_sha256,
            "original_mode": item.original_mode,
            "original_bytes": base64.b64encode(item.original_bytes).decode("ascii"),
            "install_result": item.install_result,
        } for item in state.source_patches]
    if state.system_ledger is not None:
        document["system_ledger"] = state.system_ledger
    text = render_state(document)
    record_path, copy_path_ = state_paths(path)
    data = text.encode("utf-8")
    if _holds(copy_path_, data) and _holds(record_path, data):
        return False
    # The copy first. A run stopped between the two leaves the newer copy, which is the one read (choose_state_text).
    atomic_write_text(copy_path_, text, mode=STATE_MODE, force_mode=True)
    atomic_write_text(record_path, text, mode=STATE_MODE, force_mode=True)
    _LOADED[str(record_path)] = ((_signature(record_path), _signature(copy_path_)), text)
    return True


def _holds(path: Path, data: bytes) -> bool:
    try:
        return (not path.is_symlink() and path.is_file() and path.stat().st_mode & 0o777 == STATE_MODE
                and path.read_bytes() == data)
    except OSError:
        return False


def render_state(document: Any) -> str:
    """The state's JSON text, which the YAML parser of releases before 26.12.06.1 reads back as the same document. It is
    UTF-8 rather than escapes, since that parser reads an escaped character outside the Basic Multilingual Plane as two
    halves. The characters it refuses or changes are escaped, and floats (it reads 1e+20 as a string) and keys longer
    than it reads are refused with StateValidationError."""
    _check_document(document, "state")
    text = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    return _YAML_UNSAFE.sub(lambda match: "\\u%04x" % ord(match.group()), text)


def _check_document(value: Any, where: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise StateValidationError(f"State keys must be strings: {where}")
            _check_string(key, where)
            if len(json.dumps(key, ensure_ascii=False)) > _YAML_MAX_KEY:
                raise StateValidationError(f"State key is too long: {where}")
            _check_document(item, f"{where}.{key[:40]}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _check_document(item, f"{where}[{index}]")
    elif isinstance(value, str):
        _check_string(value, where)
    elif isinstance(value, float):
        raise StateValidationError(f"State values can't be fractional numbers: {where}")
    elif value is not None and not isinstance(value, (bool, int)):
        raise StateValidationError(f"State values must be JSON: {where}")


def _check_string(value: str, where: str) -> None:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise StateValidationError(f"State text must be Unicode text: {where}") from exc


def delete_state_file(path: Path) -> None:
    """Remove the record, then its copy. An uninstall stopped between the two still finds a state to finish from."""
    record_path, copy_path_ = state_paths(path)
    atomic_delete(record_path)
    atomic_delete(copy_path_)
    _LOADED.pop(str(record_path), None)


def remove_stale_record(path: Path) -> bool:
    """Remove a record left without its copy, by an earlier release's uninstall or rollback. Returns whether one was."""
    record_path, copy_path_ = state_paths(path)
    if copy_path_.exists() or copy_path_.is_symlink() or not record_path.is_file() or record_path.is_symlink():
        return False
    atomic_delete(record_path)
    _LOADED.pop(str(record_path), None)
    return True


def _mapping_list(raw: Any, name: str) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or any(not isinstance(item, dict) for item in raw):
        raise StateValidationError(f"{name} entries must be mappings.")
    return raw


def _require_mapping(mapping: dict[str, Any], key: str) -> dict[str, Any]:
    value = mapping.get(key)
    if not isinstance(value, dict): raise StateValidationError(f"Expected mapping at {key}.")
    return value


def _require_str(mapping: dict[str, Any], key: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value: raise StateValidationError(f"Expected non-empty string at {key}.")
    return value


def _sha256(mapping: dict[str, Any], key: str) -> str:
    value = _require_str(mapping, key).lower()
    if len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise StateValidationError(f"{key} must be SHA-256 hex.")
    return value


def _validate_config_path(path: str) -> str:
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts or not pure.parts or pure.parts[0] != "config":
        raise StateValidationError(f"State paths must stay under config/: {path}")
    return pure.as_posix()


def _validate_source_destination(path: str) -> str:
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts or len(pure.parts) < 3 or pure.parts[:2] != ("klippy", "extras"):
        raise StateValidationError(f"Source patch destination must stay under klippy/extras/: {path}")
    return pure.as_posix()


# The package id releases before 26.11.22.3 recorded, from before the project was named Valve Oil.
EARLIER_PACKAGE_ID = "qidi-max4-optimized"
PACKAGE_ID = "valve-oil"


def _current_package_id(package_id: str) -> str:
    return PACKAGE_ID if package_id == EARLIER_PACKAGE_ID else package_id
