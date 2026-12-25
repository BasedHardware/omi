import pytest

from database.pendant_journal_intake import IntakeDenied
from utils.batch_pipeline import pendant_journal_service as service
from utils.batch_pipeline.pendant_journal_wire import Source


def test_go_batch_owner_cannot_register_a_journal_epoch(monkeypatch):
    monkeypatch.setattr(service, 'elected', lambda uid: True)
    monkeypatch.setattr(service, 'session_bucket_contains', lambda uid: True)
    monkeypatch.setattr(service, 'repository', lambda *a, **kw: pytest.fail('read Firestore for a refused owner'))
    with pytest.raises(IntakeDenied, match='go batch owner'):
        service.capability('synthetic-owner', Source('d' * 64, 'e' * 32))


def test_enrollment_follows_the_percent_and_the_code_lock_closes_it(monkeypatch):
    import config.batch_pipeline_pendant_journal as journal_config

    monkeypatch.setenv('PENDANT_JOURNAL_ENROLL_PERCENT', '0')
    assert journal_config.elected('synthetic-owner') is False
    monkeypatch.setenv('PENDANT_JOURNAL_ENROLL_PERCENT', '100')
    assert journal_config.elected('synthetic-owner') is True
    monkeypatch.setattr(journal_config, 'ENROLLMENT_UNLOCKED', False)
    assert journal_config.elected('synthetic-owner') is False


def _repository(monkeypatch, in_cohort, *, serving):
    from database.pendant_journal_page import Key
    from database.batch_pipeline_privacy import privacy_owner_key

    cohort = {'in': in_cohort}
    monkeypatch.setattr(service, 'stage_name', lambda: 'dev')
    monkeypatch.setattr(service, 'session_bucket_contains', lambda uid: cohort['in'])
    monkeypatch.setattr(service, 'authority', lambda client, tx, uid, generation: generation)
    monkeypatch.setattr(service, 'python_owner_pin', lambda client, tx, uid: True)
    repo = service.repository('synthetic-owner', object(), serving=serving)
    key = Key(privacy_owner_key('synthetic-owner'), Source('d' * 64, 'e' * 32), 1 << 24, 0)
    return repo, key, cohort


def test_serving_rechecks_the_go_cohort_for_an_enrolled_owner(monkeypatch):
    repo, key, cohort = _repository(monkeypatch, False, serving=True)
    repo.authorize(None, key)  # enrolled outside the Go cohort: accepted
    cohort['in'] = True  # the owner later enters the Go cohort
    with pytest.raises(IntakeDenied, match='go batch owner'):
        repo.authorize(None, key)


def test_a_pinned_owner_never_stores_a_journal_range_whatever_the_percent(monkeypatch):
    repo, key, _ = _repository(monkeypatch, False, serving=True)  # percent 0: outside every bucket
    repo.authorize(None, key)
    monkeypatch.setattr(
        service, 'python_owner_pin', lambda client, tx, uid: False
    )  # durable to_go, go or to_python pin
    with pytest.raises(IntakeDenied, match='go batch owner'):
        repo.authorize(None, key)
    # The worker keeps processing ranges stored earlier.
    worker, key, _ = _repository(monkeypatch, False, serving=False)
    monkeypatch.setattr(service, 'python_owner_pin', lambda client, tx, uid: False)
    worker.authorize(None, key)


@pytest.mark.parametrize(
    'engine,allowed', [(None, True), ('python', True), ('to_go', False), ('go', False), ('to_python', False)]
)
def test_python_owner_pin_reads_the_durable_pin(monkeypatch, engine, allowed):
    from types import SimpleNamespace

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    row = {} if engine is None else {'batch_engine': engine, 'batch_engine_epoch': 3}
    docs = []
    ref = SimpleNamespace(get=lambda transaction: SimpleNamespace(to_dict=lambda: row))
    client = SimpleNamespace(collection=lambda name: docs.append(name) or SimpleNamespace(document=lambda key: ref))
    assert service.python_owner_pin(client, object(), 'synthetic-owner') is allowed
    assert docs and docs[0].startswith('batch_pipeline_') and docs[0].endswith('_owners')


def test_the_worker_keeps_processing_ranges_stored_before_the_cohort_change(monkeypatch):
    repo, key, _ = _repository(monkeypatch, True, serving=False)
    repo.authorize(None, key)


def test_a_go_cohort_refusal_is_held_over_http_and_websocket(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from utils.batch_pipeline.pendant_journal_routes import routes

    repo, key, cohort = _repository(monkeypatch, False, serving=True)

    async def dispatch(uid, body):
        repo.authorize(None, key)
        return {'version': 1, 'status': 'stored'}

    http, socket = routes(
        dispatch, authenticate_http=lambda: 'synthetic-owner', authenticate_socket=lambda: 'synthetic-owner'
    )
    app = FastAPI()
    app.include_router(http)
    app.include_router(socket)
    client = TestClient(app)

    def both():
        reply = client.post('/v1/pendant-journal', content=b'range')
        with client.websocket_connect('/v1/pendant-journal/stream', subprotocols=['omi.pendant.journal.v1']) as ws:
            ws.send_bytes(b'range')
            frame = ws.receive_json()
        return (reply.status_code, reply.json()['status']), frame['status']

    assert both() == ((200, 'stored'), 'stored')
    cohort['in'] = True
    assert both() == ((409, 'held'), 'held')


@pytest.mark.parametrize(
    ('enrolled', 'go_owner', 'reason'),
    [(False, False, 'enrollment disabled'), (True, True, 'go batch owner')],
    ids=['enrollment-disabled', 'go-batch-owner'],
)
def test_existing_enrollment_is_held_when_its_owner_is_no_longer_served(monkeypatch, enrolled, go_owner, reason):
    # An epoch registered earlier stays in Firestore; dispatch must still refuse it.
    from utils.batch_pipeline import pendant_journal_transport

    monkeypatch.setattr(service, 'elected', lambda uid: enrolled)
    monkeypatch.setattr(service, 'session_bucket_contains', lambda uid: go_owner)
    monkeypatch.setattr(service, 'repository', lambda *a, **kw: pytest.fail('read Firestore for a refused owner'))
    monkeypatch.setattr(pendant_journal_transport, 'handle', lambda *a, **kw: pytest.fail('served a refused owner'))
    with pytest.raises(IntakeDenied, match=reason):
        service.dispatch('synthetic-owner', b'{}', 'upload')
