# SPDX-License-Identifier: Apache-2.0
"""The checks. Subclass `Conformance` in the implementation's tests and provide a `documents_target` fixture.

The suite only reads. It drives the tools exactly as the platform would, once per person, and checks every
answer against the profile's output schema. What it proves, in order of weight:

1. a person never finds nor reads a document they may not see (two people with different rights);
2. a call without a person, or with a credential the source refuses, is refused (`identity_unavailable`);
3. the profile's caps hold (`limit`, a snippet's 300 characters, `max_chars`, paging by `next_offset`);
4. the tools served are the profile's, declared `read`, with inputs at least as permissive as the profile's.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from .profile import PROFILE_ID, input_schema, load_profile, output_schema, tools
from .target import Target, ToolFailed

SNIPPET_MAX = 300
_SDK_PREFIX = re.compile(r"^Error executing tool \w+: ")
#: What a person who may not see a document is told: the same as for one that does not exist, or a plain refusal.
HIDDEN = ("not_found", "forbidden")


def code_of(message: str) -> str:
    """The typed code at the start of a failure: `not_found: ...` is `not_found`."""
    return _SDK_PREFIX.sub("", message).split(":", 1)[0].strip()


def _operations(target: Target) -> dict[str, dict[str, Any]]:
    return {op["name"]: op for op in target.descriptor["operations"]}


class Conformance:
    """Every test takes the `documents_target` fixture (a `Target`). Nothing here is collected until subclassed."""

    # ---- helpers --------------------------------------------------------------------------------

    @staticmethod
    async def call(target: Target, tool: str, person: str | None, **arguments: Any) -> dict[str, Any]:
        """Calls a tool as `person` and checks its answer against the profile's output schema."""
        result = await target.call(tool, arguments, person)
        errors = sorted(Draft202012Validator(output_schema(tool)).iter_errors(result), key=str)
        assert not errors, f"{tool}: the answer breaks the profile's output schema: {errors[0].message}\n{result}"
        return result

    @staticmethod
    async def failure(target: Target, tool: str, person: str | None, **arguments: Any) -> str:
        """The typed code a call fails with (the test fails when it does not fail)."""
        try:
            result = await target.call(tool, arguments, person)
        except ToolFailed as failed:
            return code_of(str(failed))
        raise AssertionError(f"{tool}({arguments}) should have failed, it answered {result}")

    @classmethod
    async def search(cls, target: Target, term: str, person: str | None, **arguments: Any) -> dict[str, Any]:
        return await cls.call(target, "search_documents", person, query=term, **arguments)

    @classmethod
    async def ids_of(cls, target: Target, term: str, person: str) -> set[str]:
        return {item["id"] for item in (await cls.search(target, term, person))["items"]}

    # ---- the profile is served ------------------------------------------------------------------

    async def test_every_profile_tool_is_served(self, documents_target: Target) -> None:
        served = await documents_target.served()
        missing = sorted(set(tools()) - set(served))
        assert not missing, f"{PROFILE_ID}: tools not served: {missing}"

    async def test_the_descriptor_implements_the_profile_and_declares_every_served_tool(
        self, documents_target: Target
    ) -> None:
        assert PROFILE_ID in documents_target.descriptor.get("implements", [])
        declared = set(_operations(documents_target))
        served = set(await documents_target.served())
        assert served == declared, (
            f"served but not declared: {sorted(served - declared)}; "
            f"declared but not served: {sorted(declared - served)}"
        )

    async def test_the_profile_reads_only_and_the_descriptor_does_too(self, documents_target: Target) -> None:
        operations = _operations(documents_target)
        for name, spec in tools().items():
            assert spec["access"] == "read"
            assert operations[name]["access"] == "read", f"{name}: a document source is read only"
        assert not [n for n, op in operations.items() if op["access"] != "read"], "no write beside the profile's"

    async def test_served_inputs_accept_what_the_profile_sends(self, documents_target: Target) -> None:
        served = await documents_target.served()
        for name, spec in tools().items():
            schema = served[name]
            properties = schema.get("properties", {})
            wanted = spec["input"].get("properties", {})
            assert set(wanted) <= set(properties), (
                f"{name}: arguments not accepted: {sorted(set(wanted) - set(properties))}"
            )
            extra_required = set(schema.get("required", [])) - set(spec["input"].get("required", []))
            assert not extra_required, f"{name}: requires more than the profile: {sorted(extra_required)}"

    # ---- who it serves --------------------------------------------------------------------------

    async def test_get_provider_answers_without_a_person(self, documents_target: Target) -> None:
        provider = await self.call(documents_target, "get_provider", None)
        assert provider["name"] and provider["product"]
        assert {"search", "read"} <= set(provider["capabilities"])

    # ---- identity -------------------------------------------------------------------------------

    async def test_no_person_no_answer(self, documents_target: Target) -> None:
        """The server has no identity of its own: a call that carries no person is refused, whatever it asks."""
        t = documents_target
        calls: dict[str, dict[str, Any]] = {
            "search_documents": {"query": t.shared_term},
            "read_document": {"id": t.unknown_id},
            "list_containers": {},
        }
        for tool, arguments in calls.items():
            assert await self.failure(t, tool, None, **arguments) == "identity_unavailable", tool

    async def test_a_credential_the_source_refuses_is_identity_unavailable(self, documents_target: Target) -> None:
        t = documents_target
        if t.expired_person is None:
            pytest.skip("the implementation names no credential its source refuses")
        assert (
            await self.failure(t, "search_documents", t.expired_person, query=t.shared_term) == "identity_unavailable"
        )
        assert await self.failure(t, "list_containers", t.expired_person) == "identity_unavailable"

    # ---- search ---------------------------------------------------------------------------------

    async def test_search_answers_the_profile_for_each_person(self, documents_target: Target) -> None:
        t = documents_target
        seen: dict[str, dict[str, Any]] = {}
        for person in (t.person_a, t.person_b):
            found = await self.search(t, t.shared_term, person)
            assert found["items"], "both people may see the shared document"
            assert len(found["items"]) <= 10, "10 items when `limit` is absent"
            ids = [item["id"] for item in found["items"]]
            assert len(ids) == len(set(ids)), "a document is listed once"
            for item in found["items"]:
                assert len(item["snippet"]) <= SNIPPET_MAX
                assert item["title"].strip() and item["url"].startswith("https://")
            seen[person] = {item["id"]: item for item in found["items"]}
        # `id` is the same for everyone who may see the document, and across calls.
        assert set(seen[t.person_a]) & set(seen[t.person_b]), "the shared document has one id for both people"
        again = await self.search(t, t.shared_term, t.person_a)
        assert [i["id"] for i in again["items"]] == list(seen[t.person_a])

    async def test_search_honours_limit(self, documents_target: Target) -> None:
        t = documents_target
        everything = await self.search(t, t.shared_term, t.person_a, limit=20)
        assert len(everything["items"]) <= 20
        one = await self.search(t, t.shared_term, t.person_a, limit=1)
        assert len(one["items"]) == 1
        if len(everything["items"]) > 1:
            assert one["truncated"] is True, "more matched than returned: `truncated`"
        assert everything["truncated"] is False or len(everything["items"]) == 20

    async def test_search_modified_after(self, documents_target: Target) -> None:
        t = documents_target
        everything = await self.ids_of(t, t.shared_term, t.person_a)
        future = await self.search(t, t.shared_term, t.person_a, modified_after="2999-01-01T00:00:00Z")
        assert future["items"] == [], "nothing was modified after the year 2999"
        past = await self.search(t, t.shared_term, t.person_a, modified_after="1970-01-01T00:00:00Z")
        assert {item["id"] for item in past["items"]} == everything

    async def test_search_by_container(self, documents_target: Target) -> None:
        t = documents_target
        found = (await self.search(t, t.shared_term, t.person_a))["items"]
        named = next((item["container"] for item in found if item.get("container")), None)
        assert named, "an item says which container it lives in"
        containers = (await self.call(t, "list_containers", t.person_a, limit=50))["items"]
        chosen = [c for c in containers if c["name"] == named]
        assert chosen, f"the container {named!r} of an item is one `list_containers` lists"
        narrowed = await self.search(t, t.shared_term, t.person_a, container=chosen[0]["id"])
        assert narrowed["items"], "the shared document is in that container"
        assert {item["container"] for item in narrowed["items"]} == {named}
        others = [c for c in containers if c["name"] != named]
        if others:
            elsewhere = await self.search(t, t.shared_term, t.person_a, container=others[0]["id"])
            assert not {i["id"] for i in elsewhere["items"]} & {i["id"] for i in narrowed["items"]}

    async def test_search_refuses_what_the_profile_refuses(self, documents_target: Target) -> None:
        t = documents_target
        for arguments in (
            {"query": ""},
            {"query": "x" * 501},
            {"query": t.shared_term, "limit": 0},
            {"query": t.shared_term, "limit": 21},
            {"query": t.shared_term, "modified_after": "yesterday"},
        ):
            await self.failure(t, "search_documents", t.person_a, **arguments)

    # ---- read -----------------------------------------------------------------------------------

    async def test_read_returns_the_text_of_what_search_found(self, documents_target: Target) -> None:
        t = documents_target
        for person in (t.person_a, t.person_b):
            items = (await self.search(t, t.shared_term, person))["items"]
            for item in items:
                document = await self.call(t, "read_document", person, id=item["id"])
                assert document["id"] == item["id"] and document["title"] == item["title"]
                assert document["text"].strip(), "the shared document has text"
                assert len(document["text"]) <= 20000, "20000 characters when `max_chars` is absent"
                assert (document["next_offset"] is not None) is document["truncated"]

    async def test_read_pages_by_next_offset(self, documents_target: Target) -> None:
        t = documents_target
        items = (await self.search(t, t.long_term, t.person_a))["items"]
        assert items, "person A finds the long document"
        item_id = items[0]["id"]
        whole = await self.call(t, "read_document", t.person_a, id=item_id, max_chars=60000)
        first = await self.call(t, "read_document", t.person_a, id=item_id, max_chars=1000)
        assert len(first["text"]) <= 1000
        assert first["truncated"] is True and first["next_offset"] == len(first["text"]), (
            "the long document does not fit in 1000 characters, and the next page starts where this one ends"
        )
        text, page, pages = first["text"], first, 1
        while page["truncated"]:
            page = await self.call(
                t, "read_document", t.person_a, id=item_id, max_chars=1000, offset=page["next_offset"]
            )
            assert len(page["text"]) <= 1000
            text += page["text"]
            pages += 1
            assert pages < 500, "paging never ends"
        assert page["next_offset"] is None
        assert text == whole["text"], "the pages put end to end are the document"

    async def test_read_refuses_what_the_profile_refuses(self, documents_target: Target) -> None:
        t = documents_target
        for arguments in (
            {"id": ""},
            {"id": t.unknown_id, "max_chars": 999},
            {"id": t.unknown_id, "max_chars": 60001},
            {"id": t.unknown_id, "offset": -1},
        ):
            await self.failure(t, "read_document", t.person_a, **arguments)

    async def test_an_unknown_id_is_not_found(self, documents_target: Target) -> None:
        t = documents_target
        assert await self.failure(t, "read_document", t.person_a, id=t.unknown_id) == "not_found"

    async def test_a_malformed_id_is_refused_whatever_it_holds(self, documents_target: Target) -> None:
        """An id ends up in a request to the source: what is not an id it issued is refused before anything is sent."""
        t = documents_target
        for bad in ("../../etc/passwd", "a/b", "id?x=1#y", "a b", "%2e%2e", "x" * 1000, "\u0000"):
            assert await self.failure(t, "read_document", t.person_a, id=bad) in ("invalid_arguments", "not_found"), bad

    async def test_a_document_that_cannot_be_read_says_why(self, documents_target: Target) -> None:
        t = documents_target
        if not t.unreadable:
            pytest.skip("the implementation reads every format of its fake")
        for term, code in t.unreadable.items():
            items = (await self.search(t, term, t.person_a))["items"]
            assert items, f"person A finds the document {term!r} stands for"
            assert await self.failure(t, "read_document", t.person_a, id=items[0]["id"]) == code, term

    # ---- containers -----------------------------------------------------------------------------

    async def test_list_containers_answers_the_profile(self, documents_target: Target) -> None:
        t = documents_target
        everything = (await self.call(t, "list_containers", t.person_a))["items"]
        assert everything and len(everything) <= 20, "20 when `limit` is absent"
        assert len({c["id"] for c in everything}) == len(everything)
        one = (await self.call(t, "list_containers", t.person_a, limit=1))["items"]
        assert len(one) == 1
        named = (await self.call(t, "list_containers", t.person_a, query=everything[0]["name"]))["items"]
        assert everything[0]["id"] in {c["id"] for c in named}
        for arguments in ({"limit": 0}, {"limit": 51}, {"query": ""}):
            await self.failure(t, "list_containers", t.person_a, **arguments)

    # ---- the promise: only what the person may see ---------------------------------------------

    async def test_a_persons_private_document_is_neither_found_nor_read_by_another(
        self, documents_target: Target
    ) -> None:
        t = documents_target
        for owner, other, term in (
            (t.person_a, t.person_b, t.private_a_term),
            (t.person_b, t.person_a, t.private_b_term),
        ):
            mine = (await self.search(t, term, owner))["items"]
            assert mine, f"the owner finds their own private document ({term!r})"
            theirs = (await self.search(t, term, other))["items"]
            assert not {i["id"] for i in mine} & {i["id"] for i in theirs}, "a private document leaked into a search"
            assert not {i["title"] for i in mine} & {i["title"] for i in theirs}, "a private title leaked"
            assert not {i["snippet"] for i in mine if i["snippet"]} & {i["snippet"] for i in theirs}, "a snippet leaked"
            for item in mine:
                read = await self.call(t, "read_document", owner, id=item["id"])
                assert read["text"].strip()
                refused = await self.failure(t, "read_document", other, id=item["id"])
                assert refused in HIDDEN, f"another person read a private document, or got {refused!r}"

    async def test_every_call_is_scoped_to_its_own_person(self, documents_target: Target) -> None:
        """Calls of two people one after the other, and interleaved, never share an answer."""
        t = documents_target
        a_first = await self.ids_of(t, t.private_a_term, t.person_a)
        b_then = await self.ids_of(t, t.private_a_term, t.person_b)
        a_again = await self.ids_of(t, t.private_a_term, t.person_a)
        assert a_first and a_first == a_again and not a_first & b_then, "a person's rights were cached for another"
        # What is not shared is not in a listing of containers' documents either: the shared term finds
        # the same shared document for both, and nothing private rides along.
        for person, forbidden_term in ((t.person_a, t.private_b_term), (t.person_b, t.private_a_term)):
            assert not await self.ids_of(t, forbidden_term, person)

    # ---- the profile itself ---------------------------------------------------------------------

    def test_the_profile_itself_is_well_formed(self) -> None:
        profile = load_profile()
        assert [t["name"] for t in profile["tools"]] == [
            "get_provider",
            "search_documents",
            "read_document",
            "list_containers",
        ]
        assert all(t["access"] == "read" and not t.get("human_approval") for t in profile["tools"])
        for name in tools():
            Draft202012Validator.check_schema(input_schema(name))
            Draft202012Validator.check_schema(output_schema(name))
