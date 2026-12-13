# SPDX-License-Identifier: Apache-2.0
"""The `documents/documents@1` profile's conformance suite (plugins/documents/conformance), run against this
server over the fake tenant. The `documents_target` fixture (conftest.py) is all the suite needs: it calls the
server over HTTP as the platform does, once as Camille and once as Alex, whose rights differ."""

from __future__ import annotations

from tranibor_documents_conformance import Conformance


class TestDocumentsProfile(Conformance):
    """Every `test_*` it inherits runs here."""
