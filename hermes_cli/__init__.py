"""Backwards-compatibility shim redirecting legacy hermes_cli imports to aither_cli."""

import importlib
import importlib.util
import sys
from importlib.abc import MetaPathFinder


class _LegacyHermesCliFinder(MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname == "hermes_cli" or fullname.startswith("hermes_cli."):
            mapped = "aither_cli" + fullname[len("hermes_cli"):]
            spec = importlib.util.find_spec(mapped)
            if spec is not None:
                mod = importlib.import_module(mapped)
                sys.modules[fullname] = mod
                return spec
        return None


if not any(isinstance(f, _LegacyHermesCliFinder) for f in sys.meta_path):
    sys.meta_path.insert(0, _LegacyHermesCliFinder())

from aither_cli import *  # noqa: F401,F403
