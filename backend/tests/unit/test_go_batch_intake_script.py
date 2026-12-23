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


class Batch:
    """All or nothing, like a Firestore commit: every precondition is checked before any write applies."""

    def __init__(self):
        self.pending = []

    def update(self, ref, doc, option=None):
        self.pending.append((ref, ('update', doc, option)))

    def create(self, ref, doc):
        self.pending.append((ref, ('create', doc, None)))

    def commit(self, **_):
        for ref, (kind, _doc, _option) in self.pending:
            if ref.fail:
                raise ref.fail
            if kind == 'create' and ref.data is not None:
                raise gax.AlreadyExists('exists')
        for ref, write in self.pending:
            ref.writes.append(write)
            ref.data = write[1]


SEEN = []


OPENINGS = {}


@pytest.fixture(autouse=True)
def fresh_openings():
    OPENINGS.clear()


def factory(ref):
    def document(doc):
        if doc == 'go-batch-intake':
            return ref
        return OPENINGS.setdefault(doc, Ref(None))

    client = SimpleNamespace(
        collection=lambda name: SimpleNamespace(document=document),
        write_option=lambda **kw: kw,
        batch=Batch,
    )

    def make(project, database):
        SEEN.append((project, database))
        return client

    return make


def run(ref, *extra):
    return script.main(
        ['--state', 'open', *ARGS, '--confirmed-revisions', CONFIRMED, *extra],
        client_factory=factory(ref),
        now=NOW,
        allows=lambda *a: 'entry',
        ramp_revision=lambda c: 9,
        includes=lambda sha: True,
        verify=lambda sha, name: True,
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
    # The reviewed entry is not spent by an opening that did not happen.
    assert all(opening.data is None for opening in OPENINGS.values())
    ref.fail = None
    assert run(ref, '--apply') == 0 and ref.data['open'] is True
    assert [opening.data is not None for opening in OPENINGS.values()] == [True]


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
        assert (
            script.main(
                ['--state', 'open', *ARGS, '--apply', *flags],
                client_factory=factory(ref),
                now=NOW,
                allows=lambda *a: 'entry',
                ramp_revision=lambda c: 9,
                includes=lambda sha: True,
                verify=lambda s, n: True,
            )
            == 2
        )
    assert ref.writes == []
    # Pausing never needs it.
    assert script.main(['--state', 'paused', *ARGS, '--apply'], client_factory=factory(ref), now=NOW) == 0


def test_the_client_targets_the_named_production_database(capsys):
    """Production has only omi-uc1 and omi-flags: a client without a database would fail on (default)."""
    SEEN.clear()
    assert run(Ref(None)) == 0
    assert SEEN == [('based-hardware', 'omi-uc1')]
    assert 'target: based-hardware omi-uc1' in capsys.readouterr().out


def test_opening_is_refused_while_the_incident_holds_the_ramp_or_a_service_serves_another_revision(capsys):
    ref = Ref(None)
    common = ['--state', 'open', *ARGS, '--confirmed-revisions', CONFIRMED, '--apply']
    assert (
        script.main(
            common,
            client_factory=factory(ref),
            now=NOW,
            allows=lambda *a: None,
            ramp_revision=lambda c: 9,
            includes=lambda sha: True,
            verify=lambda s, n: True,
        )
        == 2
    )
    assert 'incident-29267' in capsys.readouterr().err
    assert (
        script.main(
            common,
            client_factory=factory(ref),
            now=NOW,
            allows=lambda *a: 'entry',
            ramp_revision=lambda c: 9,
            includes=lambda sha: True,
            verify=lambda s, n: n != 'apid',
        )
        == 2
    )
    assert 'apid' in capsys.readouterr().err
    assert ref.writes == []


def entry(actor='ops.alice', revision=9, date='2026-12-22'):
    return (
        f'#29267 prod go-batch-intake OPEN actor={actor} ramp-revision={revision} date={date} '
        'reason=SCA-10339 resume enrolled owners\n'
    )


def test_the_incident_check_fails_closed(tmp_path, monkeypatch):
    path = tmp_path / 'incident.txt'
    monkeypatch.setattr(script, 'GO_BATCH_INCIDENT', path)
    hold = '#29267 prod go-batch-bucket-percent HOLD\n'
    increase = '#29267 prod go-batch-bucket-percent revision=92 percent=1.0 actor=a reason=r\n'
    cases = {
        'hold': '# note\n' + hold,
        'blank line after hold': '# note\n' + hold + '\n',
        'trailing text after hold': '# note\n#29267 prod go-batch-bucket-percent HOLD released\n',
        'percent increase entry': '# note\n' + increase,
        'other actor': '# note\n' + entry('someone.else'),
        'old ramp revision': '# note\n' + entry(revision=8),
        'old date': '# note\n' + entry(date='2026-12-21'),
        'no final newline': '# note\n' + entry().rstrip('\n'),
        'non-note line before': 'stray\n' + entry(),
        'empty': '',
    }
    for name, text in cases.items():
        path.write_text(text)
        assert script.incident_allows_open('ops.alice', 9, '2026-12-22') is None, name
    path.write_text('# note\n' + hold + entry() + '\n')  # a reviewed entry, blank line after it
    assert script.incident_allows_open('ops.alice', 9, '2026-12-22') == entry().strip()
    monkeypatch.setattr(script, 'GO_BATCH_INCIDENT', tmp_path / 'missing.txt')
    assert script.incident_allows_open('ops.alice', 9, '2026-12-22') is None


def test_one_entry_opens_intake_once(tmp_path, monkeypatch, capsys):
    """After a pause, or after the control document is deleted, the same line cannot reopen intake."""
    path = tmp_path / 'incident.txt'
    path.write_text('# note\n' + entry())
    monkeypatch.setattr(script, 'GO_BATCH_INCIDENT', path)
    ref = Ref(None)
    OPENINGS.clear()

    def open_it():
        return script.main(
            ['--state', 'open', *ARGS, '--confirmed-revisions', CONFIRMED, '--apply'],
            client_factory=factory(ref),
            now=NOW,
            ramp_revision=lambda c: 9,
            includes=lambda sha: True,
            verify=lambda s, n: True,
        )

    assert open_it() == 0 and ref.data['open'] is True and ref.data['ramp_revision'] == 9
    assert script.main(['--state', 'paused', *ARGS, '--apply'], client_factory=factory(ref), now=NOW) == 0
    assert ref.data['open'] is False
    ref.data = None  # deleting the intake control must not make the entry reusable
    assert open_it() == 2 and 'already opened' in capsys.readouterr().err


def test_the_percent_guard_accepts_the_increase_entry_that_replaces_the_open_line(tmp_path, monkeypatch):
    """The OPEN line starts '#29267', not '# ', so it must be replaced, never left above the increase entry."""
    from database import rollout_cohorts as store

    path = tmp_path / 'incident.txt'
    monkeypatch.setattr(store, 'GO_BATCH_INCIDENT', path)
    before = {'percents': {store.GO_BATCH_BUCKET_PERCENT: 0.0}}
    after = {'percents': {store.GO_BATCH_BUCKET_PERCENT: 1.0}}
    increase = '#29267 prod go-batch-bucket-percent revision=9 percent=1.0 actor=ops.alice reason=SCA-10339 ramp\n'
    path.write_text('# note\n' + increase)  # the OPEN line was replaced
    store.require_go_batch_entry('prod', before, after, 9, 'ops.alice', 'SCA-10339 ramp')
    path.write_text('# note\n' + entry() + increase)  # the OPEN line was left behind
    with pytest.raises(store.RampDocumentError):
        store.require_go_batch_entry('prod', before, after, 9, 'ops.alice', 'SCA-10339 ramp')


def test_an_older_commit_is_refused_even_if_it_serves_everywhere(tmp_path, capsys):
    import subprocess

    def git(*args):
        return subprocess.run(
            ['git', '-C', str(tmp_path), '-c', 'user.name=t', '-c', 'user.email=t@t', *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git('init', '-q')
    (tmp_path / 'backend/scripts').mkdir(parents=True)
    (tmp_path / 'README').write_text('old')
    git('add', '-A')
    git('commit', '-qm', 'old')
    old = git('rev-parse', 'HEAD')
    (tmp_path / 'backend/scripts/go_batch_intake.py').write_text('# this change')
    git('add', '-A')
    git('commit', '-qm', 'new')
    new = git('rev-parse', 'HEAD')
    assert script.contains_change(old, tmp_path) is False
    assert script.contains_change(new, tmp_path) is True
    ref = Ref(None)
    everywhere = ','.join(f'{name}={old}' for name in script.UPLOAD_SERVICES)
    code = script.main(
        ['--state', 'open', *ARGS, '--confirmed-revisions', everywhere, '--apply'],
        client_factory=factory(ref),
        now=NOW,
        allows=lambda *a: 'entry',
        ramp_revision=lambda c: 9,
        verify=lambda sha, name: True,  # serving_has says every service serves it
        includes=lambda sha: script.contains_change(sha, tmp_path),
    )
    assert code == 2 and ref.writes == [] and 'do not contain the intake pause change' in capsys.readouterr().err
