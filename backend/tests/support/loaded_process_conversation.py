"""Load process_conversation fresh with its database, LLM and provider imports stubbed."""

import hashlib
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType

from testing.import_isolation import AutoMockModule, load_module_fresh, package_submodule_stubs, stub_modules

BACKEND_DIR = Path(__file__).resolve().parents[2]

STUBBED = [
    'anthropic',
    'av',
    'database._client',
    'database.firestore_read_metrics',
    'database.cache',
    'database.redis_db',
    'database.conversations',
    'database.memories',
    'database.short_term_memories',
    'database.action_items',
    'database.folders',
    'database.users',
    'database.user_usage',
    'database.vector_db',
    'database.chat',
    'database.apps',
    'database.goals',
    'database.notifications',
    'database.trends',
    'database.calendar_meetings',
    'database.screen_activity',
    'database.auth',
    'deepgram',
    'firebase_admin',
    'firebase_admin.messaging',
    'firebase_admin.auth',
    'google.cloud.firestore',
    'google.cloud.firestore_v1',
    # Real code imports Or from this submodule; a plain stub parent cannot serve submodules.
    'google.cloud.firestore_v1.base_query',
    'langchain_core',
    'langchain_core.output_parsers',
    'langchain_core.callbacks',
    'langchain_core.language_models',
    'langchain_core.prompts',
    'langchain_core.runnables',
    'langchain_core.tools',
    'langchain_openai',
    'openai',
    'pinecone',
    'pytz',
    'tiktoken',
    'typesense',
    'modal',
    'utils.cloud_tasks',
    'utils.other.storage',
    'utils.webhooks',
    'utils.task_sync',
    'utils.analytics',
    'utils.llm.memories',
    'utils.llm.conversation_processing',
    'utils.llm.external_integrations',
    'utils.llm.trends',
    'utils.llm.goals',
    'utils.llm.chat',
    'utils.llm.clients',
    'utils.llm.usage_tracker',
    'utils.conversations.factory',
    'utils.conversations.subjects',
    'utils.conversations.transcript_chunks',
    'utils.conversations.calendar_linking',
    'utils.notifications',
    'utils.apps',
    'utils.executors',
    'utils.subscription',
    'utils.task_intelligence.workstream_association',
]


def _document_id_from_seed(seed: str) -> str:
    return str(uuid.UUID(hashlib.sha256(seed.encode()).hexdigest()[:32]))


@contextmanager
def loaded_process_conversation(*, extra_stubs: tuple[str, ...] = (), stub_metrics: bool = False):
    """Yield a fresh process_conversation module and evict it on exit.

    ``stub_metrics``: ``utils.metrics`` and ``utils.observability.*`` register Prometheus
    collectors at import. Fresh-loading and then evicting them leaves the process-wide
    CollectorRegistry populated, so the next fixture in this pytest process that fresh-loads
    ``process_conversation`` dies on a duplicated timeseries.
    """
    fakes: dict[str, ModuleType | None] = {}
    for name in (*STUBBED, *extra_stubs):
        module = AutoMockModule(name)
        if name == 'langchain_core' or name.startswith('langchain_core.'):
            module.__path__ = []  # type: ignore[attr-defined]
        fakes[name] = module
    fakes['database._client'].document_id_from_seed = _document_id_from_seed  # type: ignore[attr-defined]

    if stub_metrics:
        fakes['utils.metrics'] = AutoMockModule('utils.metrics')
        for name, module in package_submodule_stubs('utils.observability').items():
            fakes[name] = module
        # summary_delivery constructs a real Prometheus histogram at import time.
        fakes['utils.observability.batch_rollout'].CLOSED_BUCKETS = (30, 60)  # type: ignore[attr-defined]

    with stub_modules(fakes):
        module = load_module_fresh(
            'utils.conversations.process_conversation',
            str(BACKEND_DIR / 'utils' / 'conversations' / 'process_conversation.py'),
        )
        try:
            yield module
        finally:
            sys.modules.pop('utils.conversations.process_conversation', None)
