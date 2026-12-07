# Modules from QIDI's Klipper extras for sections Valve Oil's Klipper has no module of its own for
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# Third-party modules (Shake&Tune, TMC autotune, led_effect and others) install themselves into QIDI's
# ~/klipper/klippy/extras, by link or by copy. Valve Oil's Klipper loads a section's module from there when its own
# tree has none of that name, so a printer.cfg that QIDI's Klipper loads keeps loading after switching Klippers or
# updating Valve Oil. The tree's own modules always come first. QIDI's compiled modules are never loaded from there:
# the installer copies the ones the tree was checked with into it.
import importlib.util, logging, os, sys

QIDI_EXTRAS = '/home/qidi/klipper/klippy/extras'

def find(module_name, extras=None):
    """The file of module_name in QIDI's extras, a module or a package's
    __init__.py, or None."""
    extras = QIDI_EXTRAS if extras is None else extras
    if not module_name or module_name.startswith('.') or '/' in module_name \
            or module_name != module_name.strip():
        return None
    for path in (os.path.join(extras, module_name + '.py'),
                 os.path.join(extras, module_name, '__init__.py')):
        if os.path.isfile(path):
            return path
    return None

def load(module_name, path):
    """Import the module at path as extras.<module_name>, as if it were in the
    tree, so its relative imports reach the tree's modules."""
    name = 'extras.' + module_name
    if name in sys.modules:
        return sys.modules[name]
    package = os.path.basename(path) == '__init__.py'
    spec = importlib.util.spec_from_file_location(
        name, path, submodule_search_locations=(
            [os.path.dirname(path)] if package else None))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    parent = sys.modules.get('extras')
    if parent is not None:
        setattr(parent, module_name, module)
    logging.info("Loaded module '%s' from QIDI's Klipper: %s",
                 module_name, os.path.realpath(path))
    return module
