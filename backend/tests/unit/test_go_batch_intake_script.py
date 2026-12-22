import datetime as dt
from types import SimpleNamespace

from google.api_core import exceptions as gax
import pytest

from scripts import go_batch_intake as script

NOW = lambda: dt.datetime(2026, 12, 22, 20, 0, 0, tzinfo=dt.timezone.utc)  # noqa: E731
ARGS = ['--actor', 'ops.alice', '--reason', 'SCA-10339 resume enrolled owners']
CONFIRMED = ','.join(f'{name}=0123456789ab' for name in script.UPLOAD_SERVICES)


class Ref:
    def __init__(self, data):
        self.data, self.writes, self.fail = data, [], None

    def get(self, **_):
        return SimpleNamespace(exists=self.data is not None, to_dict=lambda: self.data, update_time='t1')

    def update(self, doc, option=None):
        if self.fail:
            raise self.fail
        self.writes.append(('update', doc, option))
        self.data = doc

    def create(self, doc, **_):
        if self.fail:
            raise self.fail
        self.writes.append(('create', doc, None))
        self.data = doc


def factory(ref):
    client = SimpleNamespace(
        collection=lambda name: SimpleNamespace(document=lambda doc: ref if doc == 'go-batch-intake' else None),
        write_option=lambda **kw: kw,
    )
    return lambda project: client


def run(ref, *extra):
    return script.main(
        ['--state', 'open', *ARGS, '--confirmed-revisions', CONFIRMED, *extra], client_factory=factory(ref), now=NOW
    )


def test_dry_run_reads_prints_and_writes_nothing(capsys):
    ref = Ref(None)
    assert run(ref) == 0
    out = capsys.readouterr().out
    assert 'currently PAUSED' in out and '"open": true' in out and 'Dry run' in out
    assert ref.writes == []


def test_apply_creates_when_absent_and_updates_with_a_time_precondition():
    ref = Ref(None)
    assert run(ref, '--apply') == 0
    assert ref.writes[0][0] == 'create' and ref.data['open'] is True and ref.data['updated_by'] == 'ops.alice'
    ref = Ref({'schema_version': 1, 'environment': 'prod', 'open': True})
    assert script.main(['--state', 'paused', *ARGS, '--apply'], client_factory=factory(ref), now=NOW) == 0
    kind, doc, option = ref.writes[0]
    assert kind == 'update' and doc['open'] is False and option == {'last_update_time': 't1'}


@pytest.mark.parametrize('error', [gax.FailedPrecondition('moved'), gax.AlreadyExists('raced')])
def test_a_lost_compare_and_set_writes_nothing_and_exits_3(error):
    ref = Ref(None)
    ref.fail = error
    assert run(ref, '--apply') == 3 and ref.writes == []


def test_bad_actor_or_reason_and_missing_tier_are_refused(monkeypatch):
    assert (
        script.main(
            ['--state', 'open', '--actor', 'x y', '--reason', 'SCA-10339 ok'], client_factory=factory(Ref(None))
        )
        == 2
    )
    assert script.main(['--state', 'open', '--actor', 'ops', '--reason', 'no'], client_factory=factory(Ref(None))) == 2
    monkeypatch.delenv('GCP_AGENT_TIER', raising=False)
    assert script.main(['--state', 'open', *ARGS, '--apply']) == 2


def test_opening_needs_a_revision_for_every_upload_service(capsys):
    ref = Ref(None)
    for flags in (
        [],
        ['--confirmed-revisions', 'apid=0123456789ab'],
        ['--confirmed-revisions', CONFIRMED.replace('0123456789ab', 'main', 1)],
    ):
        assert script.main(['--state', 'open', *ARGS, '--apply', *flags], client_factory=factory(ref), now=NOW) == 2
    assert ref.writes == []
    # Pausing never needs it.
    assert script.main(['--state', 'paused', *ARGS, '--apply'], client_factory=factory(ref), now=NOW) == 0
