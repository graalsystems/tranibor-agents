# SPDX-License-Identifier: Apache-2.0
"""The `vulnerability/advisories@1` profile's conformance suite (plugins/vulnerability/conformance), run against
this server over its fake. The `advisories_target` fixture (conftest.py) is all the suite needs."""

from __future__ import annotations

from tranibor_vulnerability_conformance import AdvisoriesConformance


class TestAdvisoriesProfile(AdvisoriesConformance):
    """Every `test_*` it inherits runs here."""
