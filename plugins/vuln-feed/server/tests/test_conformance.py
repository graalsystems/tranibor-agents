# SPDX-License-Identifier: Apache-2.0
"""The `vulnerability/inventory@1` and `vulnerability/exposure@1` profiles' conformance suites
(plugins/vulnerability/conformance), run against this server over its seeded feed. The `inventory_target` and
`exposure_target` fixtures (conftest.py) are all the suites need."""

from __future__ import annotations

from tranibor_vulnerability_conformance import ExposureConformance, InventoryConformance


class TestInventoryProfile(InventoryConformance):
    """Every `test_*` it inherits runs here."""


class TestExposureProfile(ExposureConformance):
    """Every `test_*` it inherits runs here, with `gone_id` the finding the seeded detector measured gone."""
