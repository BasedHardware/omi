"""Executable profiles for D's erasure/retention query boundaries."""

from datetime import datetime, timezone
from tests.support.firestore_query_drivers import DriverEntry


def entries():
    namespaces = ['batch_pipeline_prod', 'batch_pipeline_dev']
    return (
        DriverEntry(
            'database.batch_pipeline_privacy_queries.late_sweep_owners',
            neutrals={'limit': (5001, 'bounded read size only')},
        ),
        DriverEntry(
            'database.batch_pipeline_privacy_queries.owner_documents',
            base={'key': 'synthetic-owner-hash'},
            domains={'namespace': namespaces, 'table': ['jobs', 'results', 'artifacts', 'projections', 'intakes']},
            neutrals={'after': (None, 'document cursor only; filters unchanged')},
        ),
        DriverEntry(
            'database.batch_pipeline_privacy_queries.artifacts_by_owner_id',
            base={'uid': 'synthetic-owner'},
            domains={'namespace': namespaces},
            neutrals={'after': (None, 'document cursor only; filters unchanged')},
        ),
        DriverEntry(
            'database.batch_pipeline_privacy_queries.owner_artifacts',
            base={'key': 'synthetic-owner-key', 'uid': 'synthetic-owner'},
            domains={'namespace': namespaces},
            neutrals={'after': (None, 'document cursor only; filters unchanged')},
        ),
        DriverEntry(
            'database.batch_pipeline_privacy_queries.predecessor_documents',
            base={'segment_id': 'synthetic-segment'},
            domains={'namespace': namespaces},
            neutrals={'transaction': (None, 'transaction binding only')},
        ),
        DriverEntry(
            'database.batch_pipeline_privacy_queries.intakes_by_original',
            base={'path': 'raw-mobile-batch/synthetic-uid/file/digest.bin'},
            domains={'namespace': namespaces},
        ),
        DriverEntry(
            'database.batch_pipeline_privacy_queries.recordings_with_kept_files',
            base={'uid': 'synthetic-owner'},
        ),
        DriverEntry(
            'database.batch_pipeline_privacy_queries.picture_times',
            base={'uid': 'synthetic-owner', 'cid': 'synthetic-conversation'},
        ),
        DriverEntry(
            'database.batch_pipeline_privacy_queries.segment_artifacts',
            base={'segment_id': 'synthetic-segment'},
            domains={'namespace': namespaces},
            neutrals={'transaction': (None, 'transaction binding only')},
        ),
        DriverEntry(
            'database.batch_pipeline_privacy_queries.segment_intakes',
            base={'segment_id': 'synthetic-segment'},
            domains={'namespace': namespaces},
        ),
        DriverEntry(
            'database.batch_pipeline_privacy_queries.due_artifacts',
            # SCA-7909 resume cursor: the implicit (cleanup_after, __name__) order, so no new index.
            # SCA-8001 floor: a lower bound on the same field as the due bound, so no new index either.
            domains={
                'namespace': namespaces,
                'after': [None, (datetime(2026, 10, 14, tzinfo=timezone.utc), 'cursor')],
                'floor': [None, datetime(2026, 10, 13, tzinfo=timezone.utc)],
            },
            neutrals={
                'now': (datetime(2026, 10, 15, tzinfo=timezone.utc), 'timestamp operand only'),
                'limit': (500, 'bounded page size only'),
            },
        ),
    )
