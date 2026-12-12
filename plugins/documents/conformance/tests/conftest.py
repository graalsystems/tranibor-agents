# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import pytest

from tranibor_documents_conformance import Target

from .reference import target


@pytest.fixture
def documents_target() -> Target:
    return target()
