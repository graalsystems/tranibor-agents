# SPDX-License-Identifier: Apache-2.0
"""The fake data platform of `data-compute` (tests/fake_lacydon.py), loaded by path: that plugin's directory name is
not an import name, and its scenes (`sas_unsupported`, `non_equivalent`, `candidate_fails`) are this plugin's too."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

PLUGIN = Path(__file__).resolve().parents[1]
PLUGINS = PLUGIN.parent
TEMPLATE = PLUGIN / "templates" / "sas-migration"
FAKE = PLUGINS / "data-compute" / "tests" / "fake_lacydon.py"


def _load() -> ModuleType:
    name = "fake_lacydon_of_data_compute"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, FAKE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses read it back
    spec.loader.exec_module(module)
    return module


fake_lacydon = _load()
FakePlatform = fake_lacydon.FakePlatform
Scene = fake_lacydon.Scene
TOKEN = fake_lacydon.TOKEN
PROJECT = fake_lacydon.PROJECT
