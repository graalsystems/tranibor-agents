# SPDX-License-Identifier: Apache-2.0
"""Conformance suite of the `documents/documents@1` profile (plugins/documents/profiles/documents.yaml).

An implementation's own tests run it:

    # tests/conftest.py
    @pytest.fixture
    def documents_target(...) -> Target: ...      # two people whose rights differ, over the implementation's fake

    # tests/test_conformance.py
    from tranibor_documents_conformance import Conformance
    class TestDocumentsProfile(Conformance): ...

It needs the implementation's fake (or a throwaway tenant), never the platform. The check that matters most is
the profile's promise: a person never finds, nor reads, a document they may not see at the source.
"""

from .profile import PROFILE_ID, load_profile
from .suite import Conformance
from .target import Target, ToolFailed

__all__ = ["PROFILE_ID", "Conformance", "Target", "ToolFailed", "load_profile"]
