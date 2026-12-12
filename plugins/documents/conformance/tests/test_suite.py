# SPDX-License-Identifier: Apache-2.0
"""The suite passes on a correct implementation and fails on each way of breaking the profile's promise."""

from __future__ import annotations

import inspect

import pytest

from tranibor_documents_conformance import Conformance, Target

from .reference import Reference, target


class TestReferenceImplementation(Conformance):
    """Every check of the suite, run on a correct in-memory implementation: all pass."""


def checks() -> list[str]:
    return sorted(
        name for name, member in inspect.getmembers(Conformance) if name.startswith("test_") and callable(member)
    )


async def run(name: str, subject: Target) -> None:
    result = getattr(Conformance(), name)
    outcome = result(subject) if inspect.iscoroutinefunction(result) else result()
    if inspect.isawaitable(outcome):
        await outcome


@pytest.mark.parametrize("leak", ["search", "cache"])
async def test_a_search_that_ignores_rights_is_caught(leak: str) -> None:
    subject = target(Reference(leak=leak))
    with pytest.raises(AssertionError):
        await run("test_a_persons_private_document_is_neither_found_nor_read_by_another", subject)
    if leak == "cache":
        with pytest.raises(AssertionError):
            await run("test_every_call_is_scoped_to_its_own_person", subject)


async def test_a_read_that_ignores_rights_is_caught() -> None:
    subject = target(Reference(leak="read"))
    with pytest.raises(AssertionError, match="should have failed"):
        await run("test_a_persons_private_document_is_neither_found_nor_read_by_another", subject)


async def test_a_server_that_answers_without_a_person_is_caught() -> None:
    subject = target()
    reference = Reference()
    reference.person = lambda token: token or "token-of-alice"  # type: ignore[method-assign]
    ours = target(reference)
    with pytest.raises(AssertionError, match="should have failed"):
        await run("test_no_person_no_answer", ours)
    await run("test_no_person_no_answer", subject)


async def test_a_limit_that_is_not_honoured_is_caught() -> None:
    reference = Reference()
    original = reference.search

    def ignoring_limit(arguments: dict[str, object], who: str) -> dict[str, object]:
        arguments = {k: v for k, v in arguments.items() if k != "limit"}
        return original(arguments, who)

    reference.search = ignoring_limit  # type: ignore[method-assign]
    with pytest.raises(AssertionError):
        await run("test_search_honours_limit", target(reference))


async def test_a_snippet_over_300_characters_is_caught() -> None:
    reference = Reference()
    original = reference.item
    reference.item = lambda doc, who, term: {**original(doc, who, term), "snippet": "x" * 301}  # type: ignore[method-assign]
    with pytest.raises(AssertionError, match="output schema"):
        await run("test_search_answers_the_profile_for_each_person", target(reference))


async def test_text_over_max_chars_is_caught() -> None:
    reference = Reference()
    original = reference.read

    def ignoring_max_chars(arguments: dict[str, object], who: str) -> dict[str, object]:
        return original({k: v for k, v in arguments.items() if k != "max_chars"}, who)

    reference.read = ignoring_max_chars  # type: ignore[method-assign]
    with pytest.raises(AssertionError):
        await run("test_read_pages_by_next_offset", target(reference))


async def test_a_wrong_error_code_for_an_unknown_id_is_caught() -> None:
    reference = Reference()
    original = reference.read

    def other_code(arguments: dict[str, object], who: str) -> dict[str, object]:
        from tranibor_documents_conformance import ToolFailed

        if arguments["id"] == "d-nothing-here":
            raise ToolFailed("upstream_error: boom")
        return original(arguments, who)

    reference.read = other_code  # type: ignore[method-assign]
    with pytest.raises(AssertionError):
        await run("test_an_unknown_id_is_not_found", target(reference))


def test_the_suite_has_its_checks() -> None:
    assert len(checks()) >= 17
