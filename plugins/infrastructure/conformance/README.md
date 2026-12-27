# tranibor-infrastructure-conformance

The checks a server of the `infrastructure` plugin's profiles must pass: one suite per profile, each usable
alone. Run them against a fake, never a real source: the maintenance one starts maintenances.

| Profile | Suite | Fixture |
|:--|:--|:--|
| [`overview`](../profiles/overview.yaml) | `OverviewConformance` | `overview_target` → `OverviewTarget` |
| [`maintenance`](../profiles/maintenance.yaml) | `MaintenanceConformance` | `maintenance_target` → `MaintenanceTarget` |

```python
# server/tests/conftest.py
@pytest.fixture
def overview_target(fake) -> OverviewTarget:  # a fresh fake for every test
    server = build_server(fake)
    return OverviewTarget(
        call=mcp_caller(server),
        served=mcp_served(server),
        descriptor=yaml.safe_load(DESCRIPTOR.read_text()),
        missing_id=...,
        env=...,
        upkeep_env=...,  # runs, with things waiting for care
        asset_id=...,
    )


# server/tests/test_conformance.py
from tranibor_infrastructure_conformance import OverviewConformance


class TestOverviewProfile(OverviewConformance):
    pass
```

`MaintenanceTarget` takes `call`, `served`, `descriptor`, `missing_id`, `env`, `unhealthy_env`,
`limited_call` (a caller who may not start one) and `started` (how many the fake has started).

Among the checks: a tool listed in `unsupported_tools` answers `not_supported`; a tool outside
`get_provider.allowed` answers `not_allowed`; upkeep degrades nothing; the same `action_key`, sent again or
twice at once, starts one maintenance; an unhealthy environment is not maintained. The tests are `async`: set
`asyncio_mode = "auto"`.

The profiles are found at `../profiles/`, or at `TRANIBOR_INFRASTRUCTURE_PROFILES`. Install the package in a
server as an editable path dev-dependency:

```toml
[dependency-groups]
dev = ["tranibor-infrastructure-conformance"]
[tool.uv.sources]
tranibor-infrastructure-conformance = { path = "../../infrastructure/conformance", editable = true }
```
