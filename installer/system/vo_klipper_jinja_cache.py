# vo:klipper-jinja-cache
"""Keeps Klipper's compiled G-code templates between starts.

Installed by Valve Oil in Klipper's virtualenv (~/klippy-env), with a .pth file that imports it when that Python
starts. In a Klipper process (QIDI's ~/klipper or Valve Oil's ~/vo-klipper) it wraps jinja2.Environment.compile so
each macro's template is compiled once and its code kept, in memory across RESTART, FIRMWARE_RESTART and SAVE_CONFIG,
and in printer_data/.vo_klipper_jinja_cache across Klipper starts. Compiling Klipper's 220 or so templates took about
16 s of every start on the printers, and loading them from the cache takes well under a second.

A template's code is the same whatever the printer's state: printer, params and the action_ callables come from the
context at each render, and Template.from_code binds the environment. So the cache is keyed by the template's text,
the Environment options that change the generated code, the Jinja2 version and the Python bytecode version, and it
only takes environments set up as Klipper sets up its own (default filters and tests, no extensions). Templates that
fail to compile are never kept, so a syntax error is reported as before. A cache file that doesn't match its checksum
or key is ignored, and Klipper compiles as it did. Valve Oil's vo_klipper_fixes saves the file once Klipper is ready,
when this start compiled anything, with only the templates this configuration uses.

Uninstall removes this module, its .pth file and the cache file.
"""
import os
import sys

CACHE_FILE = "/home/qidi/printer_data/.vo_klipper_jinja_cache"
FORMAT = b"vo-klipper-jinja-cache 1\n"
MAX_BYTES = 16 << 20

_cache = None


def _klipper_process(argv):
    return bool(argv) and argv[0].replace(os.sep, "/").endswith("klippy/klippy.py")


class TemplateCache:
    def __init__(self, jinja2, path=CACHE_FILE):
        import importlib.util
        from jinja2 import compiler, defaults
        self.jinja2 = jinja2
        self.path = path
        self.original = jinja2.Environment.compile
        self.code_generator = compiler.CodeGenerator
        self.default_filters = defaults.DEFAULT_FILTERS
        self.default_tests = defaults.DEFAULT_TESTS
        self.key = repr((jinja2.__version__, importlib.util.MAGIC_NUMBER)).encode()
        self.entries = None
        # Templates compiled or looked up since the cache was last saved, and whether any had to be compiled.
        self.used = set()
        self.compiled = 0

    def options(self, env):
        """What in `env` changes the code a template compiles to, or None when the code can't be shared."""
        if (type(env) is not self.jinja2.Environment or env.extensions or env.finalize is not None
                or env.autoescape is not False or env.is_async or env.sandboxed
                or env.code_generator_class is not self.code_generator
                or env.filters != self.default_filters or env.tests != self.default_tests):
            return None
        return (env.block_start_string, env.block_end_string, env.variable_start_string, env.variable_end_string,
                env.comment_start_string, env.comment_end_string, env.line_statement_prefix,
                env.line_comment_prefix, env.trim_blocks, env.lstrip_blocks, env.newline_sequence,
                env.keep_trailing_newline, env.optimized)

    def compile(self, env, source, name=None, filename=None, raw=False, defer_init=False):
        options = None
        if isinstance(source, str) and name is None and filename is None and not raw and not defer_init:
            options = self.options(env)
        if options is None:
            return self.original(env, source, name, filename, raw, defer_init)
        if self.entries is None:
            self.entries = self.load()
        key = (options, source)
        code = self.entries.get(key)
        if code is None:
            code = self.original(env, source, name, filename, raw, defer_init)
            self.entries[key] = code
            self.compiled += 1
        self.used.add(key)
        return code

    def load(self):
        """The cache file's templates, or none when it is missing, damaged, or for another Jinja2 or Python."""
        import hashlib, marshal, types
        try:
            with open(self.path, "rb") as handle:
                data = handle.read(MAX_BYTES + 1)
        except OSError:
            return {}
        try:
            header, digest, key, payload = data.split(b"\n", 3)
            if header + b"\n" != FORMAT or key != self.key or len(data) > MAX_BYTES \
                    or hashlib.sha256(key + b"\n" + payload).hexdigest().encode() != digest:
                return {}
            entries = marshal.loads(payload)
        except Exception:
            return {}
        if not isinstance(entries, dict) or not all(
                isinstance(key, tuple) and len(key) == 2 and isinstance(key[1], str)
                and isinstance(code, types.CodeType) for key, code in entries.items()):
            return {}
        return entries

    def save(self):
        """Write the templates used since the last save, if any of them had to be compiled. Returns how many were
        written, or None when nothing needed writing."""
        used, compiled = self.used, self.compiled
        self.used, self.compiled = set(), 0
        if self.entries is None:
            return None
        # Templates the configuration no longer uses leave memory and the file.
        self.entries = {key: self.entries[key] for key in used if key in self.entries}
        if not compiled:
            return None
        import hashlib, marshal
        payload = marshal.dumps(self.entries)
        digest = hashlib.sha256(self.key + b"\n" + payload).hexdigest().encode()
        temporary = "%s.%d.tmp" % (self.path, os.getpid())
        try:
            with open(temporary, "wb") as handle:
                handle.write(FORMAT + digest + b"\n" + self.key + b"\n" + payload)
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
        except OSError:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
        return len(self.entries)


def install(path=CACHE_FILE):
    """Wrap jinja2.Environment.compile with a cache kept in `path`. Returns the cache."""
    global _cache
    if _cache is not None:
        return _cache
    import jinja2
    cache = TemplateCache(jinja2, path)
    original = cache.original

    def compile(self, source, name=None, filename=None, raw=False, defer_init=False):
        return cache.compile(self, source, name, filename, raw, defer_init)
    compile.__wrapped__ = original
    compile.__doc__ = original.__doc__
    jinja2.Environment.compile = compile
    _cache = cache
    return cache


def save():
    """Save the cache, when this process has one. Called by vo_klipper_fixes once Klipper is ready."""
    return None if _cache is None else _cache.save()


def stats():
    """Templates looked up, and compiled, since the cache was last saved."""
    return None if _cache is None else {"used": len(_cache.used), "compiled": _cache.compiled}


if _klipper_process(getattr(sys, "argv", None)):
    try:
        install()
    except Exception:
        # Never keep Klipper from starting: without the cache it compiles its templates as it always did.
        pass
