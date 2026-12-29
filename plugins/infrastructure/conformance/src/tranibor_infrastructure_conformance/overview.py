# SPDX-License-Identifier: Apache-2.0
"""`infrastructure/overview@1`. Subclass `OverviewConformance` and provide an `overview_target` fixture."""

from __future__ import annotations

from typing import Any

from .common import ProfileChecks
from .profile import tools
from .target import OverviewTarget


class OverviewConformance(ProfileChecks):
    PROFILE = "overview"

    def arguments(self, target: Any, tool: str) -> dict[str, Any]:
        return {"id": target.asset_id} if tool == "describe_asset" else {}

    def test_the_profile_only_reads(self) -> None:
        assert {t["access"] for t in tools(self.PROFILE).values()} == {"read"}

    async def test_the_reads_answer_the_profile(self, target: OverviewTarget) -> None:
        call, env = target.call, target.env
        unsupported = await self.unsupported(call)
        provider = await self.answer(call, "get_provider")
        assert env in provider["environments"]
        assert set(tools(self.PROFILE)) - unsupported <= set(provider["allowed"])
        for tool, arguments in (
            ("get_info", {"env": env}),
            ("get_status", {"env": env}),
            ("find_assets", {"env": env}),
            ("describe_asset", {"id": target.asset_id}),
        ):
            if tool not in unsupported:
                await self.answer(call, tool, **arguments)
        if "find_assets" not in unsupported:
            page = await self.answer(call, "find_assets", env=env, limit=1)
            assert len(page["assets"]) <= 1 and page["truncated"] == (page["total"] > len(page["assets"]))

    async def test_upkeep_is_counted_apart_and_degrades_nothing(self, target: OverviewTarget) -> None:
        if "get_status" in await self.unsupported(target.call):
            return
        status = await self.answer(target.call, "get_status", env=target.upkeep_env)
        [env] = [e for e in status["environments"] if e["name"] == target.upkeep_env]
        assert env["upkeep"] > 0 and env["problems"] == 0, env
        assert env["health"] != "degraded", env

    async def test_an_unknown_asset_is_refused(self, target: OverviewTarget) -> None:
        if "describe_asset" not in await self.unsupported(target.call):
            await self.refused(target.call, "describe_asset", id=target.missing_id)
