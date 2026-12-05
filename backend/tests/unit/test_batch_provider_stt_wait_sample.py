from scripts.batch_provider_stt_wait_sample import sample


class Snapshot:
    def __init__(self, index, data):
        self.index = index
        self.id = f'private-row-{index}'
        self.data = data

    def to_dict(self):
        return self.data


class Query:
    def __init__(self, client, cursor=0, limit=None):
        self.client, self.cursor, self.row_limit = client, cursor, limit

    def where(self, **_):
        return self

    def select(self, fields):
        assert fields == ['provider_attempts', 'provider_intent', 'stt_route']
        return self

    def order_by(self, field):
        assert field == '__name__'
        return self

    def limit(self, value):
        return Query(self.client, self.cursor, value)

    def start_after(self, snapshot):
        return Query(self.client, snapshot.index + 1, self.row_limit)

    def stream(self):
        limit = self.row_limit or len(self.client.rows)
        rows = self.client.rows[self.cursor : self.cursor + limit]
        self.client.reads += len(rows)
        return rows

    def get(self):
        return list(self.stream())


class Collection:
    def __init__(self, client):
        self.client = client

    def where(self, **_):
        return Query(self.client)


class Client:
    def __init__(self, rows):
        self.rows = [Snapshot(index, row) for index, row in enumerate(rows)]
        self.reads = 0

    def collection(self, name):
        assert name == 'batch_pipeline_prod_jobs'
        return Collection(self)


def _attempt(token, started_at, eligible_at=None, source=None):
    attempt = {'token': token, 'started_at': started_at}
    if eligible_at is not None:
        attempt['eligible_at'] = eligible_at
    if source is not None:
        attempt['eligibility_source'] = source
    return attempt


def test_sample_pairs_and_deduplicates_attempts_without_emitting_identifiers():
    client = Client(
        [
            {
                'stt_route': {'stt_route': 'provider'},
                'provider_attempts': [
                    _attempt('private-a', 110, 100, 'provider_admission'),
                    _attempt('private-b', 200, 150, 'vendor_held_redrive'),
                    _attempt('outside-window', 300, 250, 'provider_admission'),
                ],
                'provider_intent': _attempt('private-b', 200, 150, 'vendor_held_redrive'),
            },
            {
                'stt_route': {'stt_route': 'provider'},
                'provider_attempts': [
                    _attempt('private-c', 190),
                    _attempt('private-d', 220, 100, 'eligibility_observed'),
                ],
                'provider_intent': _attempt('private-c', 190),
            },
        ]
    )

    result = sample(client, stage='prod', since=100, until=250, page_size=10, max_pages=2)

    assert result['deduplicated_attempt_count'] == 4
    assert result['paired_count'] == 2 and result['missing_count'] == 2
    assert result['p95_wait_seconds'] == 50 and result['oldest_wait_seconds'] == 50
    assert result['truncated_passes'] == 0
    assert result['timestamp_provenance'] == {
        'missing': 1,
        'provider_admission': 1,
        'untrusted_eligibility_observed': 1,
        'vendor_held_redrive': 1,
    }
    assert all(token not in str(result) for token in ('private-a', 'private-b', 'private-c', 'private-d'))
    assert all(row_id not in str(result) for row_id in ('private-row-0', 'private-row-1'))


def test_sample_caps_the_pass_and_reports_truncation():
    client = Client(
        [
            {'stt_route': {'stt_route': 'provider'}, 'provider_attempts': [_attempt('private-a', 110, 100)]},
            {'stt_route': {'stt_route': 'provider'}, 'provider_attempts': [_attempt('private-b', 120, 100)]},
        ]
    )

    result = sample(client, stage='prod', since=100, until=200, page_size=1, max_pages=1)

    assert result['provider_rows_scanned'] == 1
    assert result['deduplicated_attempt_count'] == 1
    assert result['truncated_passes'] == 1
    assert client.reads == 2  # one bounded lookahead determines whether the pass was truncated
