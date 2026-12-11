"""Backwards-compatibility shim redirecting legacy hermes_cli imports to aither_cli.

Uses a true alias Loader so ``hermes_cli.X`` and ``aither_cli.X`` always resolve to
the EXACT SAME module object in ``sys.modules`` (sharing all locks, registries, and
state — preventing nested cross-alias deadlocks on ``auth.lock``).
"""

import importlib
import importlib.machinery
import importlib.util
import sys
from importlib.abc import Loader, MetaPathFinder


class _AliasModuleLoader(Loader):
    def __init__(self, target_name: str) -> None:
        self._target_name = target_name

    def create_module(self, spec):
        mod = importlib.import_module(self._target_name)
        sys.modules[spec.name] = mod
        return mod

    def exec_module(self, module):
        # Target module was already executed by importlib.import_module().
        return None


class _LegacyHermesCliFinder(MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname == "hermes_cli" or fullname.startswith("hermes_cli."):
            mapped = "aither_cli" + fullname[len("hermes_cli"):]
            target_spec = importlib.util.find_spec(mapped)
            if target_spec is not None:
                is_pkg = target_spec.submodule_search_locations is not None
                spec = importlib.machinery.ModuleSpec(
                    fullname,
                    _AliasModuleLoader(mapped),
                    origin=target_spec.origin,
                    is_package=is_pkg,
                )
                if is_pkg:
                    spec.submodule_search_locations = list(target_spec.submodule_search_locations)
                return spec
        return None


if not any(isinstance(f, _LegacyHermesCliFinder) for f in sys.meta_path):
    sys.meta_path.insert(0, _LegacyHermesCliFinder())

from aither_cli import *  # noqa: F401,F403
