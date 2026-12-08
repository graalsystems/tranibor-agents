# SPDX-License-Identifier: Apache-2.0
"""The scriptable fake of the data platform is `data-compute`'s (`plugins/data-compute/tests/fake_lacydon.py`):
one fake for the plugins that reach the platform through the connector `compute`. Loaded by path (a directory
with a hyphen is not importable)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_PATH = Path(__file__).resolve().parents[2] / "data-compute" / "tests" / "fake_lacydon.py"
_NAME = "fake_lacydon_shared"
if _NAME not in sys.modules:
    _spec = importlib.util.spec_from_file_location(_NAME, _PATH)
    assert _spec is not None and _spec.loader is not None
    _module = importlib.util.module_from_spec(_spec)
    sys.modules[_NAME] = _module
    _spec.loader.exec_module(_module)

fake = sys.modules[_NAME]
FakePlatform = fake.FakePlatform
Scene = fake.Scene
TOKEN = fake.TOKEN
RECON_JOB = fake.RECON_JOB
EXCEPTIONS_HEADER = fake.EXCEPTIONS_HEADER
