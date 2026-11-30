# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

The platform fills these variables from the plugin's `config_schema` (`servers/vuln-advisories.yaml`). Every
field has a default: an instance with nothing configured reads every public source without an NVD key.
`VULN_ADVISORIES_FAKE=1` serves seeded records through the same code (an `httpx.MockTransport`), so tests and
demos need no network. The token variables are shared (`envs.py`).
"""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import Field, SecretStr

from .envs import CommonSettings, common, split

#: Every source this server knows, in the order `get_provider` names them.
SOURCES = ("osv", "nvd", "epss", "kev", "ubuntu", "endoflife")
BANDS = ("P1", "P2", "P3", "P4")
DEFAULT_SLA_DAYS = {"P1": 7, "P2": 30, "P3": 90, "P4": 180}
DEFAULT_CACHE_MINUTES = 360
FAKE_ENV = "VULN_ADVISORIES_FAKE"


def _integer(source: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = source.get(name, "").strip()
    if not raw:
        return default
    if not raw.isdigit() or not low <= int(raw) <= high:
        raise ValueError(f"{name} must be a whole number from {low} to {high}, not {raw!r}")
    return int(raw)


class Settings(CommonSettings):
    #: The sources this instance reads; any other is never called.
    sources: tuple[str, ...] = SOURCES
    #: Sent to NVD as `apiKey` when set (a higher rate limit); never logged.
    nvd_api_key: SecretStr | None = None
    #: Days to fix (or to record an exception) per band.
    sla_days: dict[str, int] = Field(default_factory=lambda: dict(DEFAULT_SLA_DAYS))
    #: How long an answer of a source is reused.
    cache_minutes: int = DEFAULT_CACHE_MINUTES

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        import os

        source = os.environ if env is None else env
        base = common(source, "vuln-advisories")
        wanted = tuple(dict.fromkeys(s.lower() for s in split(source.get("VULN_ADVISORIES_SOURCES", ""))))
        unknown = sorted(set(wanted) - set(SOURCES))
        if unknown:
            raise ValueError(f"VULN_ADVISORIES_SOURCES: unknown sources {unknown}; known: {', '.join(SOURCES)}")
        key = source.get("VULN_ADVISORIES_NVD_API_KEY", "").strip()
        sla = {
            band: _integer(source, f"VULN_ADVISORIES_SLA_DAYS_{band}", DEFAULT_SLA_DAYS[band], 0, 3650)
            for band in BANDS
        }
        return cls(
            sources=tuple(s for s in SOURCES if s in wanted) if wanted else SOURCES,
            nvd_api_key=SecretStr(key) if key else None,
            sla_days=sla,
            cache_minutes=_integer(source, "VULN_ADVISORIES_CACHE_MINUTES", DEFAULT_CACHE_MINUTES, 0, 7 * 24 * 60),
            # The fake answers from seeded records through the same code; it needs nothing of the configuration
            # (that is how the platform starts it), and honours what is given (a test's SLA days).
            fake=source.get(FAKE_ENV, "") in ("1", "true", "yes"),
            **base,
        )
