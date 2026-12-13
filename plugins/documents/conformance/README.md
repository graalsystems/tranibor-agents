# tranibor-documents-conformance

The checks every `documents/documents@1` server must pass ([`../profiles/documents.yaml`](../profiles/documents.yaml),
[`../profiles/PROFILE.md`](../profiles/PROFILE.md)).

```python
# server/tests/conftest.py
@pytest.fixture
def documents_target(...) -> Target:
    return Target(
        call=call,                 # async (tool, arguments, person) -> structured result, or raises ToolFailed(message)
        served=served,             # async () -> {tool name: served input schema}
        descriptor=descriptor,     # servers/<name>.yaml, loaded
        person_a=A, person_b=B,    # what `call` needs to act as each of two people whose rights differ
        shared_term="lighthouse",  # a word found by a document both may see
        private_a_term="tangerine",  # a word found only by a document A alone may see
        private_b_term="graphite",   # ... and one only B may see
        long_term="marathon",      # a word found by a document A may see whose text is over 3000 characters
        unknown_id=a_well_formed_id_that_names_nothing,
        unreadable={"sandstone": "unsupported_format"},  # optional: a word -> the code reading that document fails with
                                                     # (`unsupported_format`, `too_large`, `no_text_layer`)
        expired_person=a_credential_the_source_refuses,  # optional
    )

# server/tests/test_conformance.py
from tranibor_documents_conformance import Conformance

class TestDocumentsProfile(Conformance):
    pass
```

The two people, the three words and the documents are the provider's fake's: the suite only reads. The three words
are found by **no other document**, and the shared document, the long one and every document `unreadable` does not name
must be readable by the person who finds them (the suite reads what it finds). `person` is whatever the
implementation needs to act as someone (the token the platform would hand the server, for a server that reads it from
a header); `None` is a call that carries no person at all, which must fail with `identity_unavailable`. A
`ToolFailed` message starts with the typed code (`not_found: ...`); the SDK's `Error executing tool x: ` before it is
stripped.

`Target` is a plain dataclass: write the adapter over what the server speaks (an in-process MCP client, JSON-RPC over
HTTP as `plugins/documents-sharepoint/server/tests/conftest.py` does, a live tenant). The profile is found at
`../profiles/documents.yaml`, or at `TRANIBOR_DOCUMENTS_PROFILE`.

What it checks: the tools served are the profile's, declared `read`, with inputs at least as permissive as the
profile's; `get_provider` needs no person and every other tool refuses a call without one; `search_documents`
answers the profile's schema for each person, with one stable `id` for a shared document, honours `limit`,
`modified_after` and `container`, and refuses what the profile refuses; `read_document` pages by `next_offset` back
to the whole text, refuses what the profile refuses, answers `not_found` for an unknown id and `invalid_arguments`
or `not_found` for a malformed one; `list_containers` answers the profile's schema; and **a person's private
document is neither found, nor read, nor hinted at by another**, in a search, by its id, or by an answer cached
across people.

Its own tests (`tests/`) run the suite on a reference implementation (`tests/reference.py`) and on variants that break
the promise.

```sh
cd plugins/documents/conformance && uv sync --all-extras --dev && uv run pytest -q
```

Install it in a server as an editable path dev-dependency:

```toml
[dependency-groups]
dev = ["tranibor-documents-conformance"]
[tool.uv.sources]
tranibor-documents-conformance = { path = "../../documents/conformance", editable = true }
```
