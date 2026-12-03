import json
from pathlib import Path

from database.batch_pipeline_indexes import BATCH_PIPELINE_INDEX_REQUIREMENTS
from database.firestore_index_registry import firebase_index_manifest
from scripts.batch_pipeline_ttl import ttl_resources
from scripts.batch_provider_stt_wait_sample import DEFAULT_MAX_PAGES, DEFAULT_PAGE_SIZE, sample


class Snapshot:
    def __init__(self, row_id, data):
        self.id = row_id
        self.data = data

    def to_dict(self):
        return self.data


class Query:
    def __init__(self, client, filters=(), after=None, row_limit=None):
        self.client = client
        self.filters = filters
        self.after = after
        self.row_limit = row_limit

    def where(self, *, filter):
        return Query(self.client, (*self.filters, filter), self.after, self.row_limit)

    def select(self, fields):
        assert fields == ['started_at', 'eligible_at', 'eligibility_source']
        return self

    def order_by(self, field):
        assert field == 'started_at'
        return self

    def limit(self, value):
        return Query(self.client, self.filters, self.after, value)

    def start_after(self, snapshot):
        return Query(self.client, self.filters, snapshot, self.row_limit)

    def _rows(self):
        rows = sorted(self.client.rows, key=lambda row: (row.data.get('started_at', 0), row.id))
        for field_filter in self.filters:
            field = field_filter.field_path
            operator = field_filter.op_string
            value = field_filter.value
            if operator == '==':
                rows = [row for row in rows if row.data.get(field) == value]
            elif operator == '>=':
                rows = [row for row in rows if row.data.get(field) is not None and row.data[field] >= value]
            elif operator == '<':
                rows = [row for row in rows if row.data.get(field) is not None and row.data[field] < value]
            else:
                raise AssertionError(f'unexpected filter {operator}')
        if self.after is not None:
            after_key = (self.after.data['started_at'], self.after.id)
            rows = [row for row in rows if (row.data['started_at'], row.id) > after_key]
        return rows[: self.row_limit] if self.row_limit is not None else rows

    def stream(self):
        rows = self._rows()
        self.client.document_reads += len(rows)
        return rows

    def get(self):
        return list(self.stream())


class Collection:
    def __init__(self, client):
        self.client = client

    def where(self, *, filter):
        return Query(self.client).where(filter=filter)


class Client:
    def __init__(self, rows, *, current_jobs=()):
        self.rows = [Snapshot(f'private-evidence-key-{index}', row) for index, row in enumerate(rows)]
        self.current_jobs = list(current_jobs)
        self.document_reads = 0
        self.collections = []

    def collection(self, name):
        self.collections.append(name)
        assert name == 'batch_pipeline_prod_provider_attempt_evidence'
        return Collection(self)


def _attempt(started_at, eligible_at=None, source=None, *, stage='prod'):
    attempt = {'stage': stage, 'started_at': started_at}
    if eligible_at is not None:
        attempt['eligible_at'] = eligible_at
    if source is not None:
        attempt['eligibility_source'] = source
    return attempt


def test_sample_keeps_attempts_after_current_route_changes_or_intent_clears():
    # These current job states no longer identify provider work, but the immutable
    # evidence rows remain queryable without reading the jobs collection.
    client = Client(
        [
            _attempt(110, 100, 'provider_admission'),
            _attempt(200, 150, 'vendor_held_redrive'),
            _attempt(300, 250, 'provider_admission'),
            _attempt(190),
            _attempt(220, 220, 'eligibility_observed'),
            _attempt(230, 210, 'provider_admission', stage='dev'),
        ],
        current_jobs=[
            {'stt_route': {'stt_route': 'gpu'}, 'provider_intent': None},
            {'stt_route': {'stt_route': 'provider'}, 'provider_intent': None},
        ],
    )

    result = sample(client, stage='prod', since=100, until=250, page_size=10, max_pages=2)

    assert client.collections == ['batch_pipeline_prod_provider_attempt_evidence']
    assert client.current_jobs[0]['stt_route']['stt_route'] == 'gpu'
    assert client.current_jobs[1]['provider_intent'] is None
    assert result['attempt_evidence_rows_scanned'] == 4
    assert result['result_cap_documents'] == 20
    assert result['document_read_cap_including_lookahead'] == 21
    assert result['lookahead_rows_returned'] == 0
    assert result['deduplicated_attempt_count'] == 4
    assert result['paired_count'] == 2 and result['missing_count'] == 2
    assert result['coverage'] == 0.5
    assert result['p95_wait_seconds'] == 50 and result['oldest_wait_seconds'] == 50
    assert result['truncated_passes'] == 0
    assert result['timestamp_provenance'] == {
        'missing': 1,
        'provider_admission': 1,
        'untrusted_eligibility_observed': 1,
        'vendor_held_redrive': 1,
    }
    assert all(identifier not in str(result) for identifier in ('private-evidence-key-', 'token', 'transcript'))


def test_sample_caps_the_window_and_reports_the_lookahead():
    client = Client(
        [
            _attempt(110, 100, 'provider_admission'),
            _attempt(120, 100, 'provider_admission'),
        ]
    )

    result = sample(client, stage='prod', since=100, until=200, page_size=1, max_pages=1)

    assert result['attempt_evidence_rows_scanned'] == 1
    assert result['result_cap_documents'] == 1
    assert result['document_read_cap_including_lookahead'] == 2
    assert result['lookahead_rows_returned'] == 1
    assert result['deduplicated_attempt_count'] == 1
    assert result['truncated_passes'] == 1
    assert client.document_reads == 2


def test_default_document_read_cap_includes_lookahead():
    assert DEFAULT_PAGE_SIZE == 500
    assert DEFAULT_MAX_PAGES == 100
    assert DEFAULT_PAGE_SIZE * DEFAULT_MAX_PAGES + 1 == 50_001


def test_sample_reports_zero_coverage_without_fabricating_pairs():
    result = sample(Client([]), stage='prod', since=100, until=200, page_size=1, max_pages=1)

    assert result['deduplicated_attempt_count'] == 0
    assert result['paired_count'] == result['missing_count'] == 0
    assert result['coverage'] is None
    assert result['p95_wait_seconds'] is None
    assert result['truncated_passes'] == 0


def test_attempt_evidence_index_and_ttl_cover_both_stages():
    requirements = {
        requirement.collection_group: requirement
        for requirement in BATCH_PIPELINE_INDEX_REQUIREMENTS
        if requirement.identifier.endswith('_provider_attempt_evidence')
    }
    assert set(requirements) == {
        'batch_pipeline_prod_provider_attempt_evidence',
        'batch_pipeline_dev_provider_attempt_evidence',
    }
    expected_fields = [('stage', 'ASCENDING'), ('started_at', 'ASCENDING'), ('__name__', 'ASCENDING')]
    manifest = firebase_index_manifest()
    for collection, requirement in requirements.items():
        assert [(field.field_path, field.order) for field in requirement.fields] == expected_fields
        assert requirement.to_manifest() in manifest['indexes']

    policy = Path(__file__).resolve().parents[2] / 'deploy' / 'batch-pipeline' / 'provider-attempt-retention.json'
    retention = json.loads(policy.read_text())
    assert retention['attempt_evidence_retention_days'] == 30
    assert ttl_resources('demo-synthetic', policy_path=policy) == [
        f'projects/demo-synthetic/databases/(default)/collectionGroups/{collection}/fields/expires_at'
        for collection in (
            'batch_pipeline_prod_provider_attempt_evidence',
            'batch_pipeline_dev_provider_attempt_evidence',
        )
    ]
