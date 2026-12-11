"""setup.py — PEP 517 wheel/sdist build support for awsh-tui."""

import os
from setuptools import setup

_ROOT = os.path.dirname(os.path.abspath(__file__))


def _root_py_modules():
    """Include root-level .py modules (cli, run_agent, hermes_state, toolsets, etc.)."""
    try:
        names = os.listdir(_ROOT)
    except OSError:
        return []
    return sorted(
        name[:-3]
        for name in names
        if name.endswith(".py") and name != "setup.py"
    )


setup(py_modules=_root_py_modules())
