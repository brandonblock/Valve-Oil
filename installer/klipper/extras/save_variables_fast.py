# Faster SAVE_VARIABLE for Valve Oil.
#
# QIDI's SAVE_VARIABLE rewrites saved_variables.cfg from the values it holds in
# memory, then reads and parses the whole file back. That takes about 40 ms on
# Klipper's main thread for every variable, even when the value is unchanged,
# and print start and end save several variables in a row.
#
# This handler writes the same file and keeps the same values in memory, but it
# skips a save that would not change the stored value, takes the new value from
# memory instead of re-reading the file it just wrote, and replaces the file
# atomically so a power cut during the write cannot leave it half written.
# Variable names and values whose trip through the file is not exact, and any
# error, go to QIDI's handler unchanged.
#
# QIDI's Box modules save their own variables the same slow way, without
# SAVE_VARIABLE: box_extras and box2base through save_variable, box485 through
# _save_variable. Box print start saves about 20 variables, most of them
# unchanged, which held Klipper's main loop for 1.3 s, and every tool change
# saves about 8 more. Those methods get the same treatment. They write a name
# as given and let the file lowercase it, so a name whose lowercase form is
# already saved keeps the saved value and moves to where the name sorts; the
# faster save reproduces that, and falls back to QIDI's method for anything
# else it can't reproduce exactly.
#
# The file's text is written directly, the bytes ConfigParser writes for
# names it would only lowercase and values with no "%" or line break, in a
# tenth of the time; anything else goes through ConfigParser as before. A Box
# save of the value already saved, the most common save, is answered from
# the last full check of the same saved variables when it names a saved
# variable in lowercase with an exact value of the same type and text.
#
# Valve Oil's own variables were named tltg_ before 26.11.18.2 and are vo_
# now. When Klipper starts, each tltg_ variable whose vo_ name isn't saved yet
# is saved under that name too, with the same value. The tltg_ variables stay,
# so an earlier release still finds its settings.

import ast
import configparser
import copy
import io
import logging
import math
import os
import re

NAME = re.compile(r"[a-z0-9_]+\Z")
VENDOR_NAME = re.compile(r"[A-Za-z0-9_]+\Z")
# Box modules: object name, save method, attribute holding save_variables.
VENDOR_SAVES = (("box_extras", "save_variable", "save_variables"),
                ("box2base", "save_variable", "save_variables"),
                ("box485", "_save_variable", "sv"))
_SCALARS = (str, int, bool, type(None))


def _exact(value):
    """Whether value comes back from its repr unchanged."""
    kind = type(value)
    if kind in _SCALARS:
        return True
    if kind is float:
        return math.isfinite(value)
    if kind is list or kind is tuple:
        return all(_exact(item) for item in value)
    if kind is dict:
        return all(type(key) in _SCALARS
                   or (type(key) is float and math.isfinite(key))
                   for key in value) \
            and all(_exact(item) for item in value.values())
    return False


_PLAIN = (str, int, float, bool, type(None))


def _plain_copy(value):
    """copy.deepcopy of saved values. Dicts, lists, and tuples of plain
    values are copied directly, several times faster, and anything else, or
    a dict or list held twice, by copy.deepcopy."""
    def copied(value):
        kind = type(value)
        if kind in _PLAIN:
            return value
        if kind is dict or kind is list:
            # copy.deepcopy keeps a dict or list held twice as one object.
            if id(value) in seen:
                raise TypeError(kind)
            seen.add(id(value))
            if kind is dict:
                return {key: copied(item) for key, item in value.items()}
            return [copied(item) for item in value]
        if kind is tuple:
            items = tuple(copied(item) for item in value)
            # As with copy.deepcopy, a tuple whose items copy to themselves is
            # returned as it is.
            if all(new is old for new, old in zip(items, value)):
                return value
            return items
        raise TypeError(kind)
    seen = set()
    try:
        return copied(value)
    except (TypeError, RecursionError):
        return copy.deepcopy(value)


def _file_text(items):
    """saved_variables.cfg's text for (name, value text) pairs, the bytes
    ConfigParser writes for them, or None when ConfigParser would do more
    than lowercase the names, for a name of other characters or a value with
    "%", which it checks, or a line break, which it indents."""
    lines = {}
    for name, text in items:
        if type(name) is not str or not VENDOR_NAME.match(name) \
                or type(text) is not str or "%" in text or "\n" in text:
            return None
        # A later name equal to an earlier one once lowercased replaces its
        # value and keeps its place, as in ConfigParser.
        lines[name.lower()] = text
    return "[Variables]\n%s\n" % "".join(
        "%s = %s\n" % line for line in lines.items())


def _config_text(items):
    """The file's text for (name, value text) pairs. Raises what
    ConfigParser raises for them."""
    text = _file_text(items)
    if text is not None:
        return text
    varfile = configparser.ConfigParser()
    varfile.add_section("Variables")
    for name, value in items:
        varfile.set("Variables", name, value)
    out = io.StringIO()
    varfile.write(out)
    return out.getvalue()


def _write(path, text):
    """Replace the file at path with text, keeping its mode and group."""
    path = os.path.realpath(path)
    temp = os.path.join(os.path.dirname(path),
                        ".%s.vo-tmp" % (os.path.basename(path),))
    try:
        with open(temp, "w") as f:
            f.write(text)
        try:
            st = os.stat(path)
        except FileNotFoundError:
            pass
        else:
            os.chmod(temp, st.st_mode & 0o7777)
            try:
                os.chown(temp, -1, st.st_gid)
            except OSError:
                pass
        os.replace(temp, path)
    except Exception:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


class SaveVariablesFast:
    def __init__(self, config):
        self.printer = config.get_printer()
        if not config.has_section("save_variables"):
            logging.info("vo_save_variables_fast: [save_variables] is not"
                         " configured; SAVE_VARIABLE unchanged")
            return
        self.save_vars = self.printer.load_object(config, "save_variables")
        if not all(hasattr(self.save_vars, name) for name in
                   ("allVariables", "filename", "cmd_SAVE_VARIABLE")):
            logging.info("vo_save_variables_fast: unrecognized save_variables"
                         " module; SAVE_VARIABLE unchanged")
            return
        self._copy_earlier_names()
        self.original = self.save_vars.cmd_SAVE_VARIABLE
        self.gcode = gcode = self.printer.lookup_object("gcode")
        gcode.register_command("SAVE_VARIABLE", None)
        gcode.register_command(
            "SAVE_VARIABLE", self.cmd_SAVE_VARIABLE,
            desc=getattr(self.save_vars, "cmd_SAVE_VARIABLE_help", None))
        # Modules that call the handler directly, such as box feed motion.
        self.save_vars.cmd_SAVE_VARIABLE = self.cmd_SAVE_VARIABLE
        self.printer.register_event_handler("klippy:connect",
                                            self._patch_vendor_saves)

    def _copy_earlier_names(self):
        save_vars = self.save_vars
        current = save_vars.allVariables
        if type(current) is not dict:
            return
        copies = {}
        for name, value in current.items():
            if type(name) is not str or not name.startswith("tltg_"):
                continue
            new = "vo_" + name[len("tltg_"):]
            if new not in current and NAME.match(new) and _exact(value) \
                    and "%" not in repr(value):
                copies[new] = value
        if not copies:
            return
        variables = dict(sorted(dict(current, **copies).items()))
        try:
            _write(save_vars.filename, _config_text(
                [(key, repr(val)) for key, val in variables.items()]))
        except Exception:
            logging.exception("vo_save_variables_fast: saving the vo_ names"
                              " of tltg_ variables failed")
            return
        save_vars.allVariables = variables
        logging.info("vo_save_variables_fast: saved %s under their vo_"
                     " names", ", ".join(sorted("tltg_" + name[3:]
                                                for name in copies)))

    def cmd_SAVE_VARIABLE(self, gcmd):
        save_vars = self.save_vars
        name = gcmd.get("VARIABLE")
        try:
            text = repr(ast.literal_eval(gcmd.get("VALUE")))
            value = ast.literal_eval(text)
        except Exception:
            return self.original(gcmd)
        # QIDI's file reader lowercases names and expands "%", and some values
        # do not parse back from their repr; leave those to QIDI's handler.
        if not NAME.match(name) or "%" in text or repr(value) != text:
            return self.original(gcmd)
        current = save_vars.allVariables
        if name in current and repr(current[name]) == text:
            return
        variables = _plain_copy(current)
        variables[name] = value
        # Sorted, the order QIDI's reload of the written file produces.
        variables = dict(sorted(variables.items()))
        try:
            file_text = _config_text(
                [(key, repr(val)) for key, val in variables.items()])
        except Exception:
            return self.original(gcmd)
        try:
            _write(save_vars.filename, file_text)
        except Exception:
            msg = "Unable to save variable"
            logging.exception(msg)
            raise gcmd.error(msg)
        # New objects, as QIDI's reload makes, so status updates see the change.
        save_vars.allVariables = variables
        if name in getattr(save_vars, "default_values", {}):
            setattr(save_vars, name, value)

    # ------------------------------------------------------------ Box saves
    def _patch_vendor_saves(self):
        for obj_name, method, attr in VENDOR_SAVES:
            owner = self.printer.lookup_object(obj_name, None)
            original = getattr(owner, method, None)
            if owner is None or not callable(original):
                continue
            if getattr(original, "_vo_save_variables_fast", False):
                continue
            try:
                setattr(owner, method, self._vendor_save(owner, attr, original))
            except (AttributeError, TypeError):
                logging.info("vo_save_variables_fast: %s.%s can't be "
                             "replaced; its saves are unchanged",
                             obj_name, method)

    def _vendor_save(self, owner, attr, original):
        def save_variable(varname, value):
            if getattr(owner, attr, None) is not self.save_vars \
                    or not self._save_vendor_value(varname, value):
                return original(varname, value)
        save_variable._vo_save_variables_fast = True
        return save_variable

    # The saved variables a Box save last checked whole and found sorted,
    # lowercase, and exact, and how many there were then.
    _checked = (None, 0)

    def _unchanged(self, current, varname, value):
        """Whether a Box save of varname would find value already saved,
        from the last full check of these saved variables. That check gives the
        same answer again for a lowercase name already saved, a value of the
        same type and text, and the same variables since."""
        checked, count = self._checked
        if current is not checked or len(current) != count \
                or varname not in current:
            return False
        saved = current[varname]
        return type(value) is type(saved) and _exact(value) \
            and repr(value) == repr(saved)

    def _save_vendor_value(self, varname, value):
        """Save as QIDI's Box modules do. Returns False to leave the save to
        QIDI's method."""
        save_vars = self.save_vars
        current = save_vars.allVariables
        if type(current) is not dict or type(varname) is not str \
                or not VENDOR_NAME.match(varname):
            return False
        if self._unchanged(current, varname, value):
            return True
        variables = dict(current)
        variables[varname] = value
        try:
            items = sorted(variables.items())
        except TypeError:
            return False
        # QIDI writes the names in this order and the file lowercases them;
        # a later name equal to an earlier one once lowercased replaces its
        # value but keeps its place.
        saved = {}
        texts = {}
        for name, val in items:
            if type(name) is not str or not VENDOR_NAME.match(name) \
                    or not _exact(val):
                return False
            text = repr(val)
            if "%" in text:
                return False
            key = name.lower()
            saved[key] = val
            texts[key] = text
        key = varname.lower()
        if list(saved) == list(current) \
                and texts[key] == repr(current[key]) \
                and all(saved[k] is current[k] for k in saved if k != key):
            # Found sorted, unless a capital in varname sorted it first.
            if varname == key:
                self._checked = (current, len(current))
            return True
        try:
            file_text = _config_text(list(texts.items()))
        except Exception:
            return False
        try:
            _write(save_vars.filename, file_text)
        except Exception:
            logging.exception("Unable to save variable")
            raise self.gcode.error("Unable to save variable %s as %s"
                                   % (varname, value))
        # New objects with the defaults refreshed, as QIDI's reload leaves:
        # the value the Box module passed, which it may change later, too.
        save_vars.allVariables = variables = _plain_copy(saved)
        # Checked whole, but names that sort among capitals were lowercased
        # where they stood, and the next save sorts them again.
        names = list(variables)
        if names == sorted(names):
            self._checked = (variables, len(variables))
        for name, default in getattr(save_vars, "default_values", {}).items():
            setattr(save_vars, name, variables.get(name, default))
        return True


def load_config(config):
    return SaveVariablesFast(config)
