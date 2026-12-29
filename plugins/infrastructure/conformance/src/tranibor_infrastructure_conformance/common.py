# SPDX-License-Identifier: Apache-2.0
"""The checks every profile shares. A server may implement both profiles: each suite looks at its own tools."""

from __future__ import annotations

from typing import Any, ClassVar

import pytest
from jsonschema import Draft202012Validator

from .profile import output_schema, tools
from .target import Call, ToolFailed


class ProfileChecks:
    """Nothing here is collected until a suite is subclassed as `Test...`."""

    PROFILE: ClassVar[str]

    @pytest.fixture
    def target(self, request: pytest.FixtureRequest) -> Any:
        return request.getfixturevalue(f"{self.PROFILE}_target")

    async def answer(self, call: Call, tool: str, **arguments: Any) -> dict[str, Any]:
        """Calls a tool and checks its answer against the profile's output schema."""
        result = await call(tool, arguments)
        schema = output_schema(self.PROFILE, tool)
        errors = sorted(Draft202012Validator(schema).iter_errors(result), key=str)
        assert not errors, f"{tool}: the answer breaks the profile's output schema: {errors[0].message}\n{result}"
        return result

    @staticmethod
    async def refused(call: Call, tool: str, **arguments: Any) -> str:
        with pytest.raises(ToolFailed) as raised:
            await call(tool, arguments)
        return str(raised.value)

    async def unsupported(self, call: Call) -> set[str]:
        return set((await self.answer(call, "get_provider"))["unsupported_tools"]) & set(tools(self.PROFILE))

    def arguments(self, target: Any, tool: str) -> dict[str, Any]:
        """Arguments the profile's input schema accepts, so that only the refusal under test can refuse."""
        raise NotImplementedError

    async def assert_refused_with(self, target: Any, call: Call, names: set[str], code: str) -> None:
        for tool in sorted(names):
            message = await self.refused(call, tool, **self.arguments(target, tool))
            assert message.startswith(code) or f": {code}" in message, f"{tool}: {message}"

    async def test_every_profile_tool_is_served_and_declared(self, target: Any) -> None:
        profile = f"infrastructure/{self.PROFILE}@1"
        served = set(await target.served())
        declared = {op["name"] for op in target.descriptor["operations"]}
        assert profile in target.descriptor.get("implements", [])
        missing = sorted(set(tools(self.PROFILE)) - served)
        assert not missing, f"{profile}: tools not served: {missing}"
        assert served == declared, f"served and declared differ: {sorted(served ^ declared)}"

    async def test_governance_is_at_least_the_profile_floor(self, target: Any) -> None:
        operations = {op["name"]: op for op in target.descriptor["operations"]}
        for name, spec in tools(self.PROFILE).items():
            declared = operations[name]
            assert declared["access"] == spec["access"], f"{name}: access"
            if spec.get("human_approval"):
                assert declared.get("human_approval") is True, f"{name}: human_approval may be raised, never lowered"
            assert set(spec.get("platform_arguments", [])) <= set(declared.get("platform_arguments", [])), name

    async def test_served_inputs_accept_what_the_profile_sends(self, target: Any) -> None:
        served = await target.served()
        for name, spec in tools(self.PROFILE).items():
            properties = served[name].get("properties", {})
            platform = set(spec.get("platform_arguments", []))
            wanted = set(spec["input"].get("properties", {})) | platform
            assert wanted <= set(properties), f"{name}: arguments not accepted: {sorted(wanted - set(properties))}"
            extra = set(served[name].get("required", [])) - set(spec["input"].get("required", [])) - platform
            assert not extra, f"{name}: requires more than the profile: {sorted(extra)}"

    async def test_an_unsupported_tool_answers_not_supported(self, target: Any) -> None:
        unsupported = await self.unsupported(target.call)
        if not unsupported:
            pytest.skip("this source serves every tool")
        await self.assert_refused_with(target, target.call, unsupported, "not_supported")

    async def test_a_tool_outside_allowed_answers_not_allowed(self, target: Any) -> None:
        if target.limited_call is None:
            pytest.skip("no limited caller: every caller may use every tool")
        provider = await self.answer(target.limited_call, "get_provider")
        usable = set(provider["allowed"]) | set(provider["unsupported_tools"]) | {"get_provider"}
        outside = set(tools(self.PROFILE)) - usable
        assert outside, "the limited caller must be refused at least one tool the source serves"
        await self.assert_refused_with(target, target.limited_call, outside, "not_allowed")
