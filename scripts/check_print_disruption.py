#!/usr/bin/env python3
"""Check that nothing Valve Oil runs on the printer can end a print without asking Klipper first.

Stopping or restarting a service, a host reboot, and Klipper's RESTART or FIRMWARE_RESTART end a print that is running.
In the installer and Valve Oil's services each such command must be built after a call to `ensure_no_print` in the same
function: installer/runtime/printer_disruption.py builds them for the installer, the services that can't import it
(installer/system/) carry their own, and the Rust services call `status::live::ensure_no_print`. This finds, in that
code and in the Rust services (rust/vo-services/src/, rust/crates/):

- a `systemctl` command line whose verb stops a unit (anything but start, enable, disable, mask, show, and the other
  read-only verbs; disable or mask with --now), or whose verb or units aren't spelled out, such as `["systemctl", *args]`
  or, in Rust, `systemctl` passed through a variable (`&files.systemctl`) with arguments from a function parameter;
- a command line that starts with reboot, poweroff, halt, or shutdown;
- Moonraker's service restart or stop, machine reboot or shutdown, and Klipper restart or firmware restart endpoints, and
  in Rust also Moonraker's own restart and the JSON-RPC names of all of them (`printer.restart`, `machine.reboot`);
- the G-code RESTART or FIRMWARE_RESTART as a string.

Each must sit in a function that calls `ensure_no_print` (or a guard `RUST_GUARDS` lists for the file) earlier on, or
be one of the `RUST_EXCEPTIONS`, each with its reason. Rust tests (`#[cfg(test)]`, `#[test]`) aren't scanned.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ROOTS = ("installer/runtime", "installer/system")
SKIP = ("installer/runtime/vendor/",)
SAFE_VERBS = frozenset({"start", "enable", "disable", "mask", "unmask", "daemon-reload", "reset-failed", "show",
                        "is-active", "is-enabled", "is-failed", "status", "cat"})
HOST_STOPS = frozenset({"reboot", "poweroff", "halt", "shutdown"})
ENDPOINTS = ("/machine/services/restart", "/machine/services/stop", "/machine/reboot", "/machine/shutdown",
             "/printer/restart", "/printer/firmware_restart")
GCODES = frozenset({"RESTART", "FIRMWARE_RESTART"})
GUARD = "ensure_no_print"


def _text(node) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def disruptive(node: ast.AST) -> str | None:
    """What the node builds that ends a print, or None."""
    if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
        first = _text(node.elts[0])
        if first in HOST_STOPS:
            return f"{first} command"
        if first == "systemctl":
            # The verb is the first word that isn't an option; the units after it may be variables.
            verb, options = None, []
            for element in node.elts[1:]:
                word = _text(element)
                if word is None:
                    if verb is None:
                        return "systemctl command whose verb isn't spelled out"
                    continue
                if word.startswith("-"):
                    options.append(word)
                elif verb is None:
                    verb = word
            if verb is None or verb not in SAFE_VERBS or (verb in ("disable", "mask") and "--now" in options):
                return f"systemctl {verb or ''} {' '.join(options)}".rstrip()
        return None
    text = _text(node)
    if text is not None:
        if text in GCODES:
            return f"{text} G-code"
        for endpoint in ENDPOINTS:
            if endpoint in text:
                return f"Moonraker {endpoint}"
    if isinstance(node, ast.JoinedStr):
        joined = "".join(part.value for part in node.values if isinstance(part, ast.Constant) and isinstance(part.value, str))
        for endpoint in ENDPOINTS:
            if endpoint in joined:
                return f"Moonraker {endpoint}"
    return None


def _guard_lines(function: ast.AST) -> list[int]:
    lines = []
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
            if name == GUARD:
                lines.append(node.lineno)
    return lines


def check_file(path: Path, relative: str) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
    failures = []
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent
    reported: set[int] = set()
    for node in ast.walk(tree):
        what = disruptive(node)
        if what is None or (isinstance(node, ast.Constant) and isinstance(parents.get(node), ast.JoinedStr)):
            continue
        # A constant inside a list already reported as one command isn't a second finding.
        if isinstance(parents.get(node), (ast.List, ast.Tuple)) and disruptive(parents[node]) is not None:
            continue
        function = parents.get(node)
        while function is not None and not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function = parents.get(function)
        if function is not None and any(line <= node.lineno for line in _guard_lines(function)):
            continue
        if node.lineno in reported:
            continue
        reported.add(node.lineno)
        failures.append(f"{relative}:{node.lineno}: {what} without {GUARD}() before it in the same function; build it "
                        "with installer/runtime/printer_disruption.py")
    return failures


# ---- Rust ------------------------------------------------------------------------------------------------------------

RUST_ROOTS = ("rust/vo-services/src", "rust/crates")
RUST_ENDPOINTS = ENDPOINTS + ("/server/restart",)
RUST_METHODS = frozenset({"printer.restart", "printer.firmware_restart", "machine.reboot", "machine.shutdown",
                          "machine.services.restart", "machine.services.stop", "server.restart"})
# A file's own check that counts as ensure_no_print there.
RUST_GUARDS = {
    # Busy while printing or calibrating, and when Moonraker doesn't answer with both states, so Moonraker is never
    # restarted on an answer it can't read. The restart is Moonraker's, which Klipper's print outlives.
    "rust/vo-services/src/addons/spoolman.rs": frozenset({"busy"}),
}
# (file, function): why what it builds can't end a print. An entry that no longer matches fails the check.
RUST_EXCEPTIONS = {
    ("rust/vo-services/src/qidi_agent/resume.rs", "resume"):
        "QIDI's power-loss resume sends FIRMWARE_RESTART only to a Klipper it has just read in error or shutdown, "
        "which can't be printing, before the resumed print starts.",
    ("rust/vo-services/src/qidi_block.rs", "stop_frp"):
        "Stops QIDI's frpc remote-access client, which no print uses.",
    ("rust/crates/vo-screen/src/data/commands.rs", "firmware_restart"):
        "The VO screen's Firmware restart button, which the operator presses while Klipper is stopped.",
    ("rust/crates/vo-screen/src/data/commands.rs", "restart_klipper"):
        "The VO screen's Restart button, which the operator presses while Klipper is stopped.",
}
_RUST_WRAPPERS = frozenset({"new", "from", "host", "as_ref", "to_path_buf", "to_owned", "to_string"})
_RUST_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\", "'": "'", '"': '"'}
_RAW_STRING = re.compile(r'b?r(#*)"')
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NUMBER = re.compile(r"\d[\w]*(?:\.\d[\w]*)?")
_GCODE_LINE = re.compile(r"\s*(RESTART|FIRMWARE_RESTART)(?:\s+\w+=\S*)*\s*")
_OPEN, _CLOSE = "([{", ")]}"


class RustFile:
    """A Rust file's tokens without comments: ("str", text, line), ("ident", name, line), or ("punct", char, line),
    with each bracket's match and each token's innermost enclosing bracket."""

    def __init__(self, source: str):
        self.tokens = _rust_tokens(source)
        self.match: dict[int, int] = {}
        self.enclosing: list[int | None] = []
        stack: list[int] = []
        for index, (kind, text, _) in enumerate(self.tokens):
            if kind == "punct" and text in _CLOSE and stack:
                self.match[stack[-1]] = index
                self.match[index] = stack[-1]
                stack.pop()
            self.enclosing.append(stack[-1] if stack else None)
            if kind == "punct" and text in _OPEN:
                stack.append(index)
        self.functions = self._functions()
        self.tests = self._tests()

    def text(self, index: int) -> str:
        return self.tokens[index][1] if 0 <= index < len(self.tokens) else ""

    def punct(self, index: int, char: str) -> bool:
        return 0 <= index < len(self.tokens) and self.tokens[index][0] == "punct" and self.tokens[index][1] == char

    def _body(self, start: int) -> tuple[int, int] | None:
        """The braces of the item from `start`, skipping its signature's brackets; None for one ending in `;`."""
        index = start
        while index < len(self.tokens):
            if self.punct(index, "{"):
                return index, self.match.get(index, len(self.tokens) - 1)
            if self.punct(index, ";"):
                return None
            if self.tokens[index][0] == "punct" and self.tokens[index][1] in "([" and index in self.match:
                index = self.match[index]
            index += 1
        return None

    def _functions(self) -> list[tuple[int, int, str]]:
        functions = []
        for index, (kind, text, _) in enumerate(self.tokens):
            if kind == "ident" and text == "fn" and index + 1 < len(self.tokens) and self.tokens[index + 1][0] == "ident":
                body = self._body(index + 2)
                if body:
                    functions.append((body[0], body[1], self.tokens[index + 1][1]))
        return functions

    def _tests(self) -> list[tuple[int, int]]:
        spans = []
        for index in range(len(self.tokens) - 1):
            if not (self.punct(index, "#") and self.punct(index + 1, "[")) or index + 1 not in self.match:
                continue
            end = self.match[index + 1]
            attribute = "".join(text for _, text, _ in self.tokens[index + 2:end])
            if attribute in ("test", "cfg(test)"):
                body = self._body(end + 1)
                if body:
                    spans.append((index, body[1]))
        return spans

    def function(self, index: int) -> tuple[int, int, str] | None:
        inside = [span for span in self.functions if span[0] < index < span[1]]
        return max(inside) if inside else None

    def in_test(self, index: int) -> bool:
        return any(start <= index <= end for start, end in self.tests)

    def elements(self, opening: int) -> list[tuple[int, int]]:
        """The comma-separated token ranges inside a bracket."""
        closing = self.match.get(opening, opening + 1)
        elements, start, index = [], opening + 1, opening + 1
        while index < closing:
            if self.tokens[index][0] == "punct" and self.tokens[index][1] in _OPEN and index in self.match:
                index = self.match[index] + 1
                continue
            if self.punct(index, ","):
                elements.append((start, index))
                start = index + 1
            index += 1
        if start < closing:
            elements.append((start, closing))
        return elements

    def callee(self, opening: int) -> str:
        """The name a parenthesis or bracket follows, a macro's without its `!`."""
        before = opening - 1
        if self.punct(before, "!"):
            before -= 1
        return self.text(before) if 0 <= before and self.tokens[before][0] == "ident" else ""

    def literal(self, span: tuple[int, int]) -> str | None:
        """The text of an element that is a string literal, as `"x"`, `&"x"`, `"x".to_string()`, or `String::from("x")`."""
        tokens = self.tokens[span[0]:span[1]]
        while tokens and tokens[0][1] in ("&", "mut") and tokens[0][0] != "str":
            tokens = tokens[1:]
        texts = [text for _, text, _ in tokens]
        if tokens and tokens[0][0] == "str" and (len(tokens) == 1 or (
                len(texts) == 5 and texts[1] == "." and texts[2] in ("to_string", "into", "to_owned")
                and texts[3:] == ["(", ")"])):
            return tokens[0][1]
        if texts[:5] == ["String", ":", ":", "from", "("] and len(tokens) == 7 and tokens[5][0] == "str":
            return tokens[5][1]
        return None

    def argv(self, span: tuple[int, int], before: int, depth: int = 0) -> list[str | None] | None:
        """The words of a command line's arguments: a list literal, or a variable bound to one earlier in the same
        function. None when they can't be read."""
        start, end = span
        while start < end and self.text(start) in ("&", "mut"):
            start += 1
        if self.punct(start, "[") and self.match.get(start) == end - 1:
            return [self.literal(element) for element in self.elements(start)]
        if self.text(start) == "vec" and self.punct(start + 1, "!") and self.punct(start + 2, "[") \
                and self.match.get(start + 2) == end - 1:
            return [self.literal(element) for element in self.elements(start + 2)]
        if end - start == 1 and self.tokens[start][0] == "ident" and depth < 3:
            function = self.function(before)
            name, found = self.tokens[start][1], None
            for index in range(function[0] if function else 0, before):
                if self.text(index) != "let":
                    continue
                at = index + 1 + (self.text(index + 1) == "mut")
                if self.text(at) != name:
                    continue
                equals = at + 1
                while equals < before and not self.punct(equals, "=") and not self.punct(equals, ";"):
                    equals += 1
                if self.punct(equals, "="):
                    stop = equals + 1
                    while stop < before and not self.punct(stop, ";"):
                        stop = self.match[stop] + 1 if self.tokens[stop][1] in _OPEN and stop in self.match else stop + 1
                    found = (equals + 1, stop)
            if found:
                return self.argv(found, found[0], depth + 1)
        return None

    def statement_start(self, index: int) -> int:
        """The first token of the statement, field, or list element `index` is in."""
        while index > 0:
            previous = index - 1
            if self.tokens[previous][0] == "punct" and self.tokens[previous][1] in ";,{}":
                return index
            if self.tokens[previous][0] == "punct" and self.tokens[previous][1] in _CLOSE and previous in self.match:
                index = self.match[previous]
                continue
            index = previous
        return 0

    def is_definition(self, index: int) -> bool:
        """Whether the token names or sets a constant, a static, a field, or a function rather than running anything."""
        if self.text(index - 1) in ("fn", "const", "static", "struct", "mod", "use"):
            return True
        if self.tokens[index][0] == "ident" and self.punct(index + 1, ":") and not self.punct(index + 2, ":"):
            return True
        start = self.statement_start(index)
        while self.text(start) == "pub":
            start += 1
            if self.punct(start, "(") and start in self.match:
                start = self.match[start] + 1
        if self.text(start) in ("const", "static", "use"):
            return True
        # A field set in a struct literal: `systemctl: paths::host(SYSTEMCTL)`.
        return self.tokens[start][0] == "ident" and self.punct(start + 1, ":") and not self.punct(start + 2, ":")

    def systemctl_argv(self, index: int) -> tuple[bool, list[str | None] | None]:
        """For a token naming systemctl: whether it runs a command, and that command's words after the program."""
        if self.is_definition(index):
            return False, None
        if self.tokens[index][0] == "ident" and self.punct(index + 1, "("):
            # A helper named for systemctl, called with the command's words.
            elements = self.elements(index + 1)
            return True, self.argv(elements[0], index) if elements else None
        current = index
        for _ in range(10):
            opening = self.enclosing[current]
            if opening is None or self.text(opening) == "{":
                if self.is_definition(self.statement_start(current)):
                    return False, None
                return True, None
            elements = self.elements(opening)
            position = next((n for n, (start, end) in enumerate(elements) if start <= current < end), None)
            if position is None:
                return True, None
            if self.text(opening) == "[":
                return True, [self.literal(element) for element in elements[position + 1:]]
            callee = self.callee(opening)
            if callee in _RUST_WRAPPERS and len(elements) == 1:
                if callee == "new" and self.text(opening - 4) == "Command":
                    return True, self.chained(self.match[opening])
                current = opening - 1
                continue
            if position + 1 < len(elements):
                return True, self.argv(elements[position + 1], index)
            return True, None
        return True, None

    def chained(self, closing: int) -> list[str | None] | None:
        """The words `.arg(...)` and `.args([...])` add after `Command::new(...)`."""
        words: list[str | None] = []
        index = closing + 1
        while self.punct(index, ".") and self.text(index + 1) in ("arg", "args") and self.punct(index + 2, "("):
            opening = index + 2
            elements = self.elements(opening)
            if self.text(index + 1) == "arg":
                words.extend(self.literal(element) for element in elements)
            else:
                found = self.argv(elements[0], index) if elements else None
                if found is None:
                    words.append(None)
                else:
                    words.extend(found)
            index = self.match[opening] + 1
        return words or None

    def host_stop(self, index: int) -> bool:
        """Whether a string naming reboot, poweroff, halt, or shutdown is the program of a command line."""
        opening = self.enclosing[index]
        if opening is None:
            return False
        elements = self.elements(opening)
        if self.text(opening) == "[":
            return bool(elements) and elements[0][0] <= index < elements[0][1] and self.literal(elements[0]) is not None
        return self.callee(opening) in _RUST_WRAPPERS and len(elements) == 1


def _rust_tokens(source: str) -> list[tuple[str, str, int]]:
    tokens: list[tuple[str, str, int]] = []
    index, line, length = 0, 1, len(source)
    while index < length:
        char = source[index]
        if char == "\n":
            line += 1
            index += 1
        elif char.isspace():
            index += 1
        elif source.startswith("//", index):
            end = source.find("\n", index)
            index = length if end < 0 else end
        elif source.startswith("/*", index):
            depth = 0
            while index < length:
                if source.startswith("/*", index):
                    depth, index = depth + 1, index + 2
                elif source.startswith("*/", index):
                    depth, index = depth - 1, index + 2
                    if depth == 0:
                        break
                else:
                    line += source[index] == "\n"
                    index += 1
        elif (raw := _RAW_STRING.match(source, index)) is not None:
            end = source.index('"' + raw.group(1), raw.end())
            tokens.append(("str", source[raw.end():end], line))
            line += source.count("\n", index, end)
            index = end + 1 + len(raw.group(1))
        elif char == '"' or source.startswith('b"', index):
            start = end = index + (1 if char == '"' else 2)
            text = []
            while source[end] != '"':
                if source[end] != "\\":
                    text.append(source[end])
                    end += 1
                    continue
                escaped = source[end + 1]
                if escaped == "\n":
                    end += 2
                    while end < length and source[end].isspace():
                        end += 1
                elif escaped == "u":
                    close = source.index("}", end)
                    text.append(chr(int(source[end + 3:close], 16)))
                    end = close + 1
                elif escaped == "x":
                    text.append(chr(int(source[end + 2:end + 4], 16)))
                    end += 4
                else:
                    text.append(_RUST_ESCAPES.get(escaped, escaped))
                    end += 2
            tokens.append(("str", "".join(text), line))
            line += source.count("\n", start, end)
            index = end + 1
        elif char == "'" or source.startswith("b'", index):
            quote = index if char == "'" else index + 1
            if source[quote + 1] == "\\":
                index = source.index("'", quote + 3) + 1
            elif quote + 2 < length and source[quote + 2] == "'":
                index = quote + 3
            else:
                # A lifetime or a label.
                name = _IDENT.match(source, quote + 1)
                index = name.end() if name else quote + 1
        elif (word := _IDENT.match(source, index)) is not None:
            tokens.append(("ident", word.group(), line))
            index = word.end()
        elif (number := _NUMBER.match(source, index)) is not None:
            index = number.end()
        else:
            tokens.append(("punct", char, line))
            index += 1
    return tokens


def _systemctl_finding(words: list[str | None] | None) -> str | None:
    if not words:
        return "systemctl command whose verb isn't spelled out"
    verb, options = None, []
    for word in words:
        if word is None:
            if verb is None:
                return "systemctl command whose verb isn't spelled out"
            continue
        if word.startswith("-"):
            options.append(word)
        elif verb is None:
            verb = word
    if verb is None or verb not in SAFE_VERBS or (verb in ("disable", "mask") and "--now" in options):
        return f"systemctl {verb or ''} {' '.join(options)}".rstrip()
    return None


def rust_findings(source: str) -> list[tuple[int, int, str]]:
    """(token index, line, what) for each command in a Rust file that can end a print, outside its tests."""
    rust = RustFile(source)
    findings = []
    for index, (kind, text, line) in enumerate(rust.tokens):
        if rust.in_test(index):
            continue
        what = None
        if kind == "str":
            gcode = next((found for part in text.split("\n") if (found := _GCODE_LINE.fullmatch(part))), None)
            if gcode is not None:
                what = f"{gcode.group(1)} G-code"
            elif text in RUST_METHODS:
                what = f"Moonraker {text}"
            elif any(endpoint in text for endpoint in RUST_ENDPOINTS):
                what = f"Moonraker {next(endpoint for endpoint in RUST_ENDPOINTS if endpoint in text)}"
            elif text.rsplit("/", 1)[-1] in HOST_STOPS and rust.host_stop(index):
                what = f"{text.rsplit('/', 1)[-1]} command"
        if (kind == "str" and text.rsplit("/", 1)[-1] == "systemctl") or (kind == "ident" and text.lower() == "systemctl"):
            runs, words = rust.systemctl_argv(index)
            if runs:
                what = _systemctl_finding(words)
        if what is not None:
            findings.append((index, line, what))
    return findings


def check_rust_file(path: Path, relative: str, used: set) -> list[str]:
    rust = RustFile(path.read_text(encoding="utf-8"))
    guards = {GUARD} | RUST_GUARDS.get(relative, frozenset())
    failures, reported = [], set()
    for index, line, what in rust_findings(path.read_text(encoding="utf-8")):
        function = rust.function(index)
        if function is not None:
            if (relative, function[2]) in RUST_EXCEPTIONS:
                used.add((relative, function[2]))
                continue
            if any(rust.text(at) in guards and rust.punct(at + 1, "(") for at in range(function[0], index)):
                continue
        if line in reported:
            continue
        reported.add(line)
        failures.append(f"{relative}:{line}: {what} without {GUARD}() before it in the same function; call "
                        "vo-services' status::live::ensure_no_print first, or list the function in RUST_EXCEPTIONS "
                        "in scripts/check_print_disruption.py with why it can't end a print")
    return failures


def check_rust() -> list[str]:
    failures: list[str] = []
    used: set = set()
    for root in RUST_ROOTS:
        for path in sorted((REPO_ROOT / root).rglob("*.rs")):
            relative = path.relative_to(REPO_ROOT).as_posix()
            failures.extend(check_rust_file(path, relative, used))
    for file, function in sorted(set(RUST_EXCEPTIONS) - used):
        failures.append(f"{file}: RUST_EXCEPTIONS lists {function}(), which no longer builds a command that can end a "
                        "print; remove the entry")
    return failures


def main() -> int:
    failures = []
    for root in ROOTS:
        for path in sorted((REPO_ROOT / root).rglob("*.py")):
            relative = path.relative_to(REPO_ROOT).as_posix()
            if relative.startswith(SKIP):
                continue
            failures.extend(check_file(path, relative))
    failures.extend(check_rust())
    for failure in failures:
        print(failure)
    if failures:
        print(f"{len(failures)} command(s) can end a print without checking for one.", file=sys.stderr)
        return 1
    print("Every command that can end a print checks for one first.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
