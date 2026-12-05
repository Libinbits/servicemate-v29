"""Tests for the agent core (owner A). Full tests arrive in Stage 4."""
import importlib
import pkgutil

import servicemate


def test_every_module_imports():
    """Every module in the package imports without error."""
    for mod in pkgutil.walk_packages(servicemate.__path__, "servicemate."):
        importlib.import_module(mod.name)
