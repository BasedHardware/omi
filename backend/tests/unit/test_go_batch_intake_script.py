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


SEEN = []


def factory(ref):
    client = SimpleNamespace(
        collection=lambda name: SimpleNamespace(document=lambda doc: ref if doc == 'go-batch-intake' else None),
        write_option=lambda **kw: kw,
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
        allows=lambda actor: True,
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
                allows=lambda actor: True,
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
            allows=lambda actor: False,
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
            allows=lambda actor: True,
            includes=lambda sha: True,
            verify=lambda s, n: n != 'apid',
        )
        == 2
    )
    assert 'apid' in capsys.readouterr().err
    assert ref.writes == []


def entry(actor='ops.alice'):
    return f'#29267 prod go-batch-intake OPEN actor={actor} reason=SCA-10339 resume enrolled owners\n'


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
        'no final newline': '# note\n' + entry().rstrip('\n'),
        'non-note line before': 'stray\n' + entry(),
        'empty': '',
    }
    for name, text in cases.items():
        path.write_text(text)
        assert script.incident_allows_open('ops.alice') is False, name
    path.write_text('# note\n' + hold + entry() + '\n')  # a reviewed entry, blank line after it
    assert script.incident_allows_open('ops.alice') is True
    monkeypatch.setattr(script, 'GO_BATCH_INCIDENT', tmp_path / 'missing.txt')
    assert script.incident_allows_open('ops.alice') is False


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
        allows=lambda actor: True,
        verify=lambda sha, name: True,  # serving_has says every service serves it
        includes=lambda sha: script.contains_change(sha, tmp_path),
    )
    assert code == 2 and ref.writes == [] and 'do not contain the intake pause change' in capsys.readouterr().err
