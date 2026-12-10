"""Guard for FC-hand-built-module-stub-misses-new-import: shared stub recipes load the real module.

Owns one contract: each shared hand-built stub recipe still lets the real module under test import,
and this file reports the break by name. The recipes covered are the chat router harness
(``wire_common_stubs``) and the process_conversation ``_STUBBED`` list that six suites reuse.

Evidence (main 062592ca10e, 2026-12-10). Three merges added an import that a recipe did not serve:
- #27961: ``utils.observability.firestore_request_reads`` and module-level counters.
- SCA-3508: ``utils.executors.submit_with_context``.
- e6c14e95fa4: ``google.cloud.firestore_v1.base_query``.

Nineteen suites errored at setup on main, and every backend PR whose selection included them went
red for a change it did not make.

When this fails, serve the new name from the recipe instead of from each suite:
- in ``_chat_router_test_harness``, either stub the name or serve the real module once per process;
- in ``_STUBBED``, add the stubbed submodule.
"""

from __future__ import annotations

import os
import sys
from types import ModuleType

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

import tests.unit._chat_router_test_harness as harness  # noqa: E402
from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules  # noqa: E402
from tests.unit._chat_router_test_harness import BACKEND_DIR  # noqa: E402
from tests.unit.test_process_conversation_duplicate_capture import _STUBBED  # noqa: E402


def test_process_conversation_stub_recipe_loads_the_real_module():
    fakes: dict[str, ModuleType | None] = {}
    for name in _STUBBED:
        module = AutoMockModule(name)
        if name == 'langchain_core' or name.startswith('langchain_core.'):
            module.__path__ = []  # type: ignore[attr-defined]
        fakes[name] = module

    with stub_modules(fakes):
        try:
            module = load_module_fresh(
                'utils.conversations.process_conversation',
                str(BACKEND_DIR / 'utils' / 'conversations' / 'process_conversation.py'),
            )
            assert callable(module.process_conversation)
        finally:
            sys.modules.pop('utils.conversations.process_conversation', None)


# Runs last: harness.cleanup() drops every module first imported inside it (pydantic
# submodules included), which a later fresh load in the same process cannot rebuild.
def test_chat_router_harness_recipe_loads_the_real_router():
    saved = dict(sys.modules)
    try:
        for name, path in (
            ('models', 'models'),
            ('database', 'database'),
            ('utils', 'utils'),
            ('utils.other', 'utils/other'),
            ('utils.sync', 'utils/sync'),
            ('utils.stt', 'utils/stt'),
            ('utils.llm', 'utils/llm'),
            ('utils.retrieval', 'utils/retrieval'),
        ):
            harness.install_package(name, BACKEND_DIR / path)
        harness.wire_common_stubs(harness.install_module)
        harness.install_module('models.app')
        # Scenario-specific in every chat suite, so auto-attribute stubs here.
        harness.install_module('utils.chat')
        harness.install_module('utils.retrieval.graph')
        sys.modules.pop('routers.chat', None)

        module = harness.load_real_module('routers.chat', BACKEND_DIR / 'routers' / 'chat.py')

        assert module.router is not None
    finally:
        harness.cleanup(saved)
