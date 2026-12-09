"""Klipper's G-code templates come out of the template cache exactly as Jinja2 compiles them.

The cache (installer/system/vo_klipper_jinja_cache.py) runs in every Klipper process, QIDI's and Valve Oil's, before
Klipper reads its configuration, and a template that came out of it differently would change what every macro does.
"""
from __future__ import annotations

import configparser
import contextlib
import importlib.util
import sys
import unittest
from pathlib import Path

import jinja2

from installer.runtime import klipper_jinja_cache
from installer.tests.helpers import REPO_ROOT, temp_path

# Every configuration file a printer's Klipper loads templates from: QIDI's stock configs, Valve Oil's macros and
# printer files, and the display templates Klipper loads for every printer.
CONFIG_GLOBS = (
    "installer/stock/qidi-*-defaults/**/*.cfg",
    "installer/klipper/macros/*.cfg",
    "installer/klipper/printers/*/*.cfg",
    "klipper/klippy/extras/display/display.cfg",
)


@contextlib.contextmanager
def scratch():
    yield temp_path("vo-jinja-cache-")


def load_module():
    spec = importlib.util.spec_from_file_location("vo_klipper_jinja_cache_under_test", klipper_jinja_cache.MODULE_PAYLOAD)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def templates() -> list[tuple[str, str]]:
    found = []
    for pattern in CONFIG_GLOBS:
        for path in sorted(REPO_ROOT.glob(pattern)):
            parser = configparser.RawConfigParser(strict=False, interpolation=None, delimiters=(":", "="),
                                                  inline_comment_prefixes=(";", "#"))
            try:
                parser.read_string(path.read_text(encoding="utf-8", errors="replace"))
            except configparser.Error:
                continue
            for section in parser.sections():
                for option in parser.options(section):
                    if option in {"gcode", "text"} or option.endswith("_gcode") or option.endswith("_template"):
                        found.append((f"{path.relative_to(REPO_ROOT)} [{section}] {option}", parser.get(section, option)))
    return found


class Anything(dict):
    """A printer whose every status reads as something, so templates render through their branches."""

    def __missing__(self, key):
        return Anything()

    def __getattr__(self, key):
        return Anything()

    def __float__(self):
        return 1.0

    def __int__(self):
        return 1


def render(template):
    context = {"printer": Anything(), "params": Anything(), "rawparams": "", "action_respond_info": lambda message: "",
               "action_raise_error": lambda message: "", "action_emergency_stop": lambda message="": "",
               "action_call_remote_method": lambda *args, **kwargs: "", "action_send_event": lambda *args, **kwargs: ""}
    try:
        return "rendered", template.render(context)
    except Exception as exc:
        return "error", type(exc).__name__, str(exc)


def klipper_environment():
    return jinja2.Environment("{%", "%}", "{", "}")


class CachedEnvironment:
    """jinja2.Environment.compile going through one cache, for the length of a with block."""

    def __init__(self, cache):
        self.cache = cache

    def __enter__(self):
        cache = self.cache
        self.original = jinja2.Environment.compile
        jinja2.Environment.compile = lambda env, *args, **kwargs: cache.compile(env, *args, **kwargs)
        return self

    def __exit__(self, *exc):
        jinja2.Environment.compile = self.original


class TemplateCacheTest(unittest.TestCase):
    def setUp(self):
        self.module = load_module()
        self.addCleanup(setattr, jinja2.Environment, "compile", jinja2.Environment.compile)

    def outcome(self, env, source):
        try:
            return env.from_string(source), None
        except Exception as exc:
            return None, (type(exc).__name__, str(exc))

    def test_every_printer_template_comes_from_the_cache_as_jinja2_compiles_it(self):
        # The guarantee everything else rests on: the code a template runs is the code Jinja2 would have compiled.
        sources = templates()
        self.assertGreater(len(sources), 300)
        plain = klipper_environment()
        expected = {}
        for name, source in sources:
            template, error = self.outcome(plain, source)
            expected[name] = (error, None if error else plain.compile(source), None if error else render(template))
        with scratch() as root:
            path = root / "cache"
            for phase in ("first start", "next start"):
                cache = self.module.TemplateCache(jinja2, str(path))
                with CachedEnvironment(cache):
                    env = klipper_environment()
                    for name, source in sources:
                        with self.subTest(phase=phase, template=name):
                            error, code, rendered = expected[name]
                            template, got_error = self.outcome(env, source)
                            self.assertEqual(got_error, error)
                            if error:
                                continue
                            self.assertEqual(cache.entries[(cache.options(env), source)], code)
                            self.assertEqual(render(template), rendered)
                if phase == "first start":
                    self.assertGreater(cache.compiled, 0)
                    self.assertIsNotNone(cache.save())
                else:
                    # Everything came from the file.
                    self.assertEqual(cache.compiled, 0)
                    self.assertIsNone(cache.save())

    def test_a_template_that_fails_to_compile_fails_as_before_and_is_not_kept(self):
        with scratch() as root:
            cache = self.module.TemplateCache(jinja2, str(root / "cache"))
            with CachedEnvironment(cache):
                env = klipper_environment()
                with self.assertRaises(jinja2.exceptions.TemplateSyntaxError) as raised:
                    env.from_string("{% if %}")
                env.from_string("G28")
            self.assertIn("Expected an expression", str(raised.exception))
            self.assertEqual([source for _, source in cache.entries], ["G28"])

    def test_a_damaged_or_stale_cache_file_is_ignored(self):
        with scratch() as root:
            path = root / "cache"
            cache = self.module.TemplateCache(jinja2, str(path))
            with CachedEnvironment(cache):
                klipper_environment().from_string("G1 X{params.X}")
            cache.save()
            good = path.read_bytes()
            damaged = bytearray(good)
            damaged[-10] ^= 0xFF
            other_jinja = good.replace(cache.key, cache.key.replace(jinja2.__version__.encode(), b"0.0"), 1)
            for contents in (bytes(damaged), other_jinja, good[:len(good) // 2], b"", b"\0" * 64):
                with self.subTest(size=len(contents)):
                    path.write_bytes(contents)
                    reread = self.module.TemplateCache(jinja2, str(path))
                    with CachedEnvironment(reread):
                        template = klipper_environment().from_string("G1 X{params.X}")
                    # Compiled again, as without the cache.
                    self.assertEqual(reread.compiled, 1)
                    self.assertEqual(template.render(params={"X": 5}), "G1 X5")

    def test_saving_keeps_only_the_templates_in_use_and_writes_only_after_a_compile(self):
        with scratch() as root:
            path = root / "cache"
            cache = self.module.TemplateCache(jinja2, str(path))
            with CachedEnvironment(cache):
                env = klipper_environment()
                env.from_string("OLD")
                env.from_string("KEPT")
                self.assertEqual(cache.save(), 2)
                # A RESTART after the operator edited a macro: OLD is gone from the configuration.
                env = klipper_environment()
                env.from_string("KEPT")
                env.from_string("NEW")
                self.assertEqual(cache.save(), 2)
                written = path.read_bytes()
                # A RESTART with nothing new compiled leaves the file alone.
                env = klipper_environment()
                env.from_string("KEPT")
                env.from_string("NEW")
                self.assertIsNone(cache.save())
            self.assertEqual(path.read_bytes(), written)
            reread = self.module.TemplateCache(jinja2, str(path))
            self.assertEqual(sorted(source for _, source in reread.load()), ["KEPT", "NEW"])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_other_environments_compile_as_before(self):
        # The code depends on more than Klipper's environment varies; anything else isn't shared.
        with scratch() as root:
            cache = self.module.TemplateCache(jinja2, str(root / "cache"))
            filtered = klipper_environment()
            filtered.filters["shout"] = str.upper
            with CachedEnvironment(cache):
                self.assertEqual(filtered.from_string("{ 'g28'|shout }").render(), "G28")
                jinja2.Environment(autoescape=True).from_string("<{{ x }}>")
                klipper_environment().compile("G28", raw=True)
            self.assertIsNone(cache.entries)

    def test_it_installs_itself_only_in_klipper(self):
        self.assertTrue(self.module._klipper_process(["/home/qidi/klipper/klippy/klippy.py", "printer.cfg"]))
        self.assertTrue(self.module._klipper_process(["/home/qidi/vo-klipper/klippy/klippy.py"]))
        for argv in ([], ["-c"], ["-m"], ["/home/qidi/moonraker/moonraker/moonraker.py"], ["klippy_check.py"]):
            self.assertFalse(self.module._klipper_process(argv))

    def test_the_installed_module_names_the_cache_file_uninstall_removes(self):
        self.assertEqual(self.module.CACHE_FILE, klipper_jinja_cache.CACHE_FILE)
        self.assertEqual(Path(klipper_jinja_cache.CACHE_FILE).name, klipper_jinja_cache.CACHE_NAME)


if __name__ == "__main__":
    unittest.main()
