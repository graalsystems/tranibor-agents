# SPDX-License-Identifier: Apache-2.0
"""`infrastructure/maintenance@1`. Subclass `MaintenanceConformance` and provide a `maintenance_target` fixture."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from .common import ProfileChecks
from .profile import tools
from .target import MaintenanceTarget

ACTION = "install_security_updates"


class MaintenanceConformance(ProfileChecks):
    PROFILE = "maintenance"

    def arguments(self, target: Any, tool: str) -> dict[str, Any]:
        return {
            "plan_maintenance": {"action": ACTION, "env": target.env},
            "start_maintenance": {"action": ACTION, "env": target.env, "action_key": "conformance-refused"},
            "get_maintenance": {"id": target.missing_id},
        }.get(tool, {})

    async def startable(self, target: MaintenanceTarget) -> None:
        if "start_maintenance" in await self.unsupported(target.call):
            pytest.skip("the source cannot start a maintenance: covered by the not_supported test")

    async def test_a_refusal_starts_nothing(self, target: MaintenanceTarget) -> None:
        before = target.started()
        await self.assert_refused_with(target, target.call, await self.unsupported(target.call), "not_supported")
        allowed = set((await self.answer(target.limited_call, "get_provider"))["allowed"])
        if "start_maintenance" not in allowed:
            await self.refused(target.limited_call, "start_maintenance", **self.arguments(target, "start_maintenance"))
        assert target.started() == before

    async def test_the_reads_answer_the_profile(self, target: MaintenanceTarget) -> None:
        provider = await self.answer(target.call, "get_provider")
        unsupported = await self.unsupported(target.call)
        assert target.env in provider["environments"] and target.env in provider.get("maintainable", [])
        assert set(tools(self.PROFILE)) - unsupported <= set(provider["allowed"])
        if "plan_maintenance" not in unsupported:
            await self.answer(target.call, "plan_maintenance", action=ACTION, env=target.env)
        if "get_maintenance" not in unsupported:
            await self.refused(target.call, "get_maintenance", id=target.missing_id)

    async def test_the_same_action_key_never_starts_two(self, target: MaintenanceTarget) -> None:
        await self.startable(target)
        arguments = {"action": ACTION, "env": target.env, "action_key": "conformance-key-1"}
        before = target.started()
        first = await self.answer(target.call, "start_maintenance", **arguments)
        again = await self.answer(target.call, "start_maintenance", **arguments)
        assert again["id"] == first["id"] and target.started() == before + 1
        read = await self.answer(target.call, "get_maintenance", id=first["id"])
        assert (read["id"], read["action"], read["env"]) == (first["id"], ACTION, target.env)
        if read["state"] == "running":
            await self.refused(target.call, "start_maintenance", **{**arguments, "action_key": "conformance-key-2"})
            assert target.started() == before + 1

    async def test_the_same_action_key_sent_twice_at_once_starts_one(self, target: MaintenanceTarget) -> None:
        await self.startable(target)
        arguments = {"action": ACTION, "env": target.env, "action_key": "conformance-key-3"}
        before = target.started()
        results = await asyncio.gather(
            target.call("start_maintenance", arguments),
            target.call("start_maintenance", arguments),
            return_exceptions=True,
        )
        ids = {r["id"] for r in results if isinstance(r, dict)}
        assert len(ids) == 1 and target.started() == before + 1, results

    async def test_an_unhealthy_environment_is_not_maintained(self, target: MaintenanceTarget) -> None:
        env = target.unhealthy_env
        unsupported = await self.unsupported(target.call)
        before = target.started()
        if "plan_maintenance" not in unsupported:
            plan = await self.answer(target.call, "plan_maintenance", action=ACTION, env=env)
            assert plan["ready"] is False and plan["blockers"]
        if "start_maintenance" not in unsupported:
            await self.refused(target.call, "start_maintenance", action=ACTION, env=env, action_key="conformance-key-4")
        assert target.started() == before
