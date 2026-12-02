"""Real allowance query builders across owner/global, cursor and stage profiles."""

from dataclasses import dataclass
from types import SimpleNamespace

from tests.support.firestore_query_drivers import CallerProfile, DriverEntry, CoveredByEntry


@dataclass(frozen=True)
class StoreArgument:
    namespace: str

    def __deepcopy__(self, memo):
        # Bind only after the query runner installs RecordingFirestore.
        from database._client import get_data_plane_firestore_client

        return SimpleNamespace(client=get_data_plane_firestore_client(), namespace=self.namespace)


def seed_checkpoint(client, combo, trial):
    if trial:
        from database.batch_pipeline_allowance_migration import KEY

        client.documents[f'{combo["store"].namespace}_migrations/{KEY}'] = {'after': 'previous-row'}


def entries():
    namespaces = ['batch_pipeline_prod', 'batch_pipeline_dev']
    stores = [StoreArgument(namespace) for namespace in namespaces]
    return (
        DriverEntry(
            'database.batch_pipeline_admission_view.read_jobs',
            domains={'store': stores},
            base={'uid': 'synthetic-owner'},
            neutrals={'limit': (256, 'metadata read bound'), 'timeout': (1.5, 'RPC deadline')},
            profiles=(
                CallerProfile('conversation-detail', {'conversation_ids': [['one']]}),
                CallerProfile('conversation-list', {'conversation_ids': [['one'], ['one', 'two']]}),
            ),
        ),
        DriverEntry(
            'database.batch_pipeline_store.FirestoreStore.packing_candidates',
            domains={'self': stores},
            base={'owner_key': 'synthetic-owner-hash'},
        ),
        DriverEntry(
            'database.batch_pipeline_store.FirestoreStore.allowance_owners',
            domains={'self': stores},
            neutrals={'now': (3000000.0, 'due clock operand only'), 'limit': (20, 'page bound only')},
        ),
        DriverEntry(
            'database.batch_pipeline_store.FirestoreStore.allowance_page',
            domains={
                'self': stores,
                'owner_key': [None, 'synthetic-owner-hash'],
                'after': [None, [1.0, 'previous']],
                'before': [None, 3000000.0],
            },
            neutrals={'limit': (100, 'page bound only')},
        ),
        DriverEntry(
            'database.batch_idle_backlog.candidates',
            domains={
                'store': stores,
                'backlog': [False, True],
                'census': [False, True],
                'clock_field': ['enqueued_at', 'audio_staged_at', 'idle_clock_check_at', '__name__'],
                'after': [None, [1.0, 'old']],
            },
            neutrals={'cutoff': (1000.0, 'eligibility boundary'), 'limit': (25, 'page quota')},
        ),
        DriverEntry(
            'database.batch_idle_backlog.legacy_stock',
            domains={'store': stores},
            neutrals={'cutoff': (1000.0, 'legacy capture cutoff')},
        ),
        DriverEntry(
            'database.batch_idle_backlog.rollback_page',
            domains={'store': stores},
            neutrals={'limit': (100, 'one operator page')},
        ),
        DriverEntry(
            'database.batch_idle_backlog.owner_processing',
            domains={'store': stores},
            base={'owner_key': 'synthetic-owner-hash'},
        ),
        DriverEntry('database.batch_pipeline_store.allowance_held_count', domains={'namespace': namespaces}),
        DriverEntry(
            'database.batch_pipeline_cloud_held.held_totals',
            domains={'store': stores},
            base={'owner_key': 'synthetic-owner-hash'},
            neutrals={'timeout': (5.0, 'RPC deadline')},
        ),
        DriverEntry(
            'database.batch_pipeline_cloud_held.newest_held_page',
            domains={'store': stores, 'after': [None, [1.0, 'previous']]},
            base={'owner_key': 'synthetic-owner-hash'},
            neutrals={'limit': (100, 'page bound only'), 'timeout': (5.0, 'RPC deadline')},
        ),
        DriverEntry(
            'database.batch_pipeline_cloud_held.newest_backlog_page',
            domains={'store': stores, 'after': [None, [1.0, 'previous']]},
            base={'owner_key': 'synthetic-owner-hash'},
            neutrals={'limit': (100, 'page bound only'), 'timeout': (5.0, 'RPC deadline')},
        ),
        DriverEntry(
            'database.batch_pipeline_cloud_held.conversation_held',
            domains={'store': stores},
            base={'uid': 'synthetic-owner', 'conversation_id': 'synthetic-conversation'},
            neutrals={'timeout': (5.0, 'RPC deadline')},
        ),
        DriverEntry(
            'database.batch_pipeline_cloud_held.conversation_backlog',
            domains={'store': stores},
            base={'uid': 'synthetic-owner', 'conversation_id': 'synthetic-conversation'},
            neutrals={'timeout': (5.0, 'RPC deadline')},
        ),
        DriverEntry('database.batch_pipeline_allowance_migration.counts', domains={'store': stores}),
        DriverEntry(
            'database.batch_pipeline_allowance_migration.apply_page',
            domains={'store': stores, 'concurrency': [1, 32]},
            neutrals={
                'now': (3000000.0, 'checkpoint clock only'),
                'size': (100, 'page bound only'),
                'rate_limiter': (None, 'attempt pacing does not affect the query shape'),
            },
            trials=2,
            setup=seed_checkpoint,
        ),
        CoveredByEntry(
            'database.batch_pipeline_allowance_migration.candidates',
            covered_by=(
                'database.batch_pipeline_allowance_migration.counts',
                'database.batch_pipeline_allowance_migration.apply_page',
            ),
            reason='candidate builder returns a query; both drivers execute its count or ordered ID page',
            expect_observed=False,
            body_digest='04c9beae56ec6091544a2ec69a8ba170032dbe3670697b704db2f88d513bc5cb',
        ),
    )
