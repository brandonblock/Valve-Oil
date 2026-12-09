"""JSON twins of the bundle's YAML files, so the installer doesn't parse them with pure-Python YAML on the printer.

The bundle builder writes `<name>.parsed.json` beside `installer/package.yaml` and
`installer/supported_upgrade_sources.yaml`: what `yaml.safe_load` reads from the YAML, with the SHA-256 of the YAML text
it came from. The YAML stays the only source. A reader uses the twin only while that hash matches the YAML text it just
read, so a checkout without twins, an edited or sideloaded YAML, or a damaged twin is parsed from the YAML as before.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

SUFFIX = ".parsed.json"
SCHEMA = 1


def twin_path(path: Path) -> Path:
    return path.with_suffix(SUFFIX)


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load(path: Path, text: str) -> tuple[bool, Any]:
    """(True, value) from the twin of `path` when it was made from exactly `text`; otherwise (False, None)."""
    try:
        twin = json.loads(twin_path(path).read_bytes())
    except (OSError, ValueError):
        return False, None
    if (not isinstance(twin, dict) or twin.get("schema") != SCHEMA or "value" not in twin
            or twin.get("yaml_sha256") != text_sha256(text)):
        return False, None
    return True, twin["value"]


def render(text: str, value: Any) -> str:
    """The twin of YAML `text` whose `yaml.safe_load` result is `value`. Raises ValueError when JSON can't carry the
    value exactly (a date, a key that isn't a string, a float JSON reads back differently)."""
    try:
        rendered = json.dumps({"schema": SCHEMA, "yaml_sha256": text_sha256(text), "value": value},
                              ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"JSON can't carry this YAML exactly: {exc}") from exc
    if json.loads(rendered)["value"] != value or not _same_types(json.loads(rendered)["value"], value):
        raise ValueError("JSON can't carry this YAML exactly.")
    return rendered + "\n"


def _same_types(left: Any, right: Any) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return all(type(key) is str for key in right) and all(_same_types(left[key], right[key]) for key in right)
    if isinstance(left, list):
        return all(_same_types(a, b) for a, b in zip(left, right))
    return True


def write(path: Path) -> Path:
    """Write the twin of the YAML file at `path` and return its path."""
    import yaml

    text = path.read_text(encoding="utf-8")
    twin = twin_path(path)
    twin.write_text(render(text, yaml.safe_load(text)), encoding="utf-8")
    return twin
