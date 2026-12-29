# SPDX-License-Identifier: Apache-2.0
"""Conformance suites of the `infrastructure` plugin's profiles, one per profile, each usable alone.

An implementation's own tests run the ones it implements:

    # tests/conftest.py
    @pytest.fixture
    def overview_target(fake): return OverviewTarget(...)

    # tests/test_conformance.py
    from tranibor_infrastructure_conformance import OverviewConformance
    class TestOverviewProfile(OverviewConformance): ...

`MaintenanceConformance` takes a `maintenance_target` the same way. The suites need the implementation's fake,
never the platform, and the maintenance one starts maintenances.
"""

from .maintenance import MaintenanceConformance
from .overview import OverviewConformance
from .profile import load_profile
from .target import MaintenanceTarget, OverviewTarget, ToolFailed, mcp_caller, mcp_served

__all__ = [
    "MaintenanceConformance",
    "MaintenanceTarget",
    "OverviewConformance",
    "OverviewTarget",
    "ToolFailed",
    "load_profile",
    "mcp_caller",
    "mcp_served",
]
