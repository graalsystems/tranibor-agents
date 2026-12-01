# SPDX-License-Identifier: Apache-2.0
"""The configuration (config.py): every field has a default; what is typed is checked at start-up."""

from __future__ import annotations

import pytest

from tranibor_vuln_advisories.config import SOURCES, Settings


def test_defaults() -> None:
    settings = Settings.from_env({})
    assert settings.sources == SOURCES and settings.nvd_api_key is None
    assert settings.sla_days == {"P1": 7, "P2": 30, "P3": 90, "P4": 180}
    assert settings.cache_minutes == 360 and not settings.fake


def test_typed_values() -> None:
    settings = Settings.from_env(
        {
            "VULN_ADVISORIES_SOURCES": "KEV, osv,kev",
            "VULN_ADVISORIES_NVD_API_KEY": " s3cret-value ",
            "VULN_ADVISORIES_SLA_DAYS_P1": "3",
            "VULN_ADVISORIES_SLA_DAYS_P4": "365",
            "VULN_ADVISORIES_CACHE_MINUTES": "0",
            "TRANIBOR_INSTANCE_NAME": "advisories-eu",
        }
    )
    assert settings.sources == ("osv", "kev")
    assert settings.nvd_api_key is not None and settings.nvd_api_key.get_secret_value() == "s3cret-value"
    assert "s3cret-value" not in repr(settings)
    assert settings.sla_days == {"P1": 3, "P2": 30, "P3": 90, "P4": 365}
    assert settings.cache_minutes == 0 and settings.instance == "advisories-eu"


@pytest.mark.parametrize(
    ("name", "value", "match"),
    [
        ("VULN_ADVISORIES_SOURCES", "osv,github", "unknown sources"),
        ("VULN_ADVISORIES_SLA_DAYS_P2", "-1", "SLA_DAYS_P2"),
        ("VULN_ADVISORIES_SLA_DAYS_P3", "ten", "SLA_DAYS_P3"),
        ("VULN_ADVISORIES_CACHE_MINUTES", "99999", "CACHE_MINUTES"),
    ],
)
def test_a_wrong_value_refuses_to_start(name: str, value: str, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        Settings.from_env({name: value})
