"""Executable serving-query profiles owned by the Review feature."""

from types import SimpleNamespace
from unittest.mock import patch

from tests.support.firestore_query_drivers import CoveredByEntry, DriverEntry, FROZEN_NOW as NOW, SHAPE_UID as UID


def _changes_seed(client, combo, trial):
    if combo.get('cursor'):
        from database.review_store import safe_id

        client.documents[f'users/{UID}/review_changes/{safe_id(combo["cursor"])}'] = {'created_at': NOW}


def _project_dependencies(client):
    from contextlib import ExitStack
    from utils import entity_pages

    stack = ExitStack()
    stack.enter_context(
        patch.object(
            entity_pages, 'resolve_entity', return_value={'entity_id': 'project', 'type': 'project', 'name': 'Launch'}
        )
    )
    stack.enter_context(patch.object(entity_pages, '_facts', return_value=([], [], set())))
    stack.enter_context(patch.object(entity_pages.knowledge_graph, 'get_knowledge_edges', return_value=[]))
    stack.enter_context(patch.object(entity_pages, '_entity_page_conversation_page', return_value=({}, set())))
    stack.enter_context(patch.object(entity_pages.store, 'list_proposals', return_value=[]))
    return stack


def entries():
    return (
        DriverEntry('database.review_store.list_proposals', base={'uid': UID}),
        DriverEntry(
            'database.review_changes.list_changes',
            base={'uid': UID},
            domains={'cursor': [None, 'cursor']},
            neutrals={'now': (NOW, 'operand clock only')},
            setup=_changes_seed,
        ),
        DriverEntry(
            'database.review_journal_erasure.release_conversation',
            base={'uid': UID, 'conversation_id': 'conversation'},
            neutrals={'merged_into': (None, 'chooses the write after the same query')},
        ),
        DriverEntry(
            'database.review_journal_erasure.release_conversations',
            base={'uid': UID, 'conversation_ids': ['conversation']},
        ),
        DriverEntry('utils.entity_pages.project_refs', base={'uid': UID}),
        DriverEntry(
            'utils.entity_pages._facts',
            base={'uid': UID, 'entity_ids': ['org'], 'conversation_cache': {}},
            neutrals={
                'withheld': (frozenset(), 'ids left out of the source lookup only'),
                'history': (None, 'hides titles of rows already read; it never changes a query'),
            },
        ),
        DriverEntry('utils.entity_pages._entity_page_conversation_page', base={'uid': UID}),
        DriverEntry(
            'utils.entity_pages.get_entity_page',
            base={'uid': UID, 'entity_id': 'project'},
            neutrals={'budget': outside.BUDGET},
            patchers=(_project_dependencies,),
        ),
    )


# Preserve the existing outside drivers by identity; add this feature's owned profiles.
from tests.support import firestore_outside_query_drivers as outside

_JOURNAL = 'database.review_journal_erasure.'
_JOURNAL_DRIVERS = (_JOURNAL + 'release_conversation', _JOURNAL + 'release_conversations')
_JOURNAL_HELPERS = (
    CoveredByEntry(_JOURNAL + '_named', _JOURNAL_DRIVERS, 'the query of every caller runs here'),
    CoveredByEntry(
        _JOURNAL + '_delete_named',
        _JOURNAL_DRIVERS,
        'only calls _named, which records the query',
        expect_observed=False,
        body_digest='2b6d460eac42399926bcf95f8e5308ad10566eecc4fba56377042d4261172fd2',
    ),
    CoveredByEntry(
        _JOURNAL + 'delete_with_entries',
        _JOURNAL_DRIVERS,
        'the query of _named, inside the commit that deletes',
        expect_observed=False,
        body_digest='a3e119fa5fe3ff6a88da6ad839aec9116f72f4725d3f8a7034ca58b04b2c3099',
    ),
    CoveredByEntry(
        _JOURNAL + 'has_entries',
        _JOURNAL_DRIVERS,
        'only calls _named, which records the query',
        expect_observed=False,
        body_digest='5e3a232d929c3ac5448605ff7428f0412d907e8f1610ebeda6eaecba60bb0488',
    ),
)

registry_extension = SimpleNamespace(
    DRIVERS={**outside.DRIVERS, **{entry.function: entry for entry in entries()}},
    COVERED_BY={**outside.COVERED_BY, **{entry.function: entry for entry in _JOURNAL_HELPERS}},
    SKIPS=outside.SKIPS,
)
