"""The pre-open owner pin count reports every state and blocks on any to_python owner (SCA-10339)."""

from types import SimpleNamespace

from scripts import go_owner_pin_counts as script


class Query:
    def __init__(self, rows, filters=()):
        self.rows, self.filters = rows, filters

    def where(self, *, filter):
        return Query(self.rows, self.filters + ((filter.field_path, filter.value),))

    def count(self, alias):
        matching = [r for r in self.rows if all(r.get(k) == v for k, v in self.filters)]
        return SimpleNamespace(get=lambda: [[SimpleNamespace(value=len(matching))]])


def client(rows):
    return SimpleNamespace(collection=lambda name: Query(rows) if name == script.COLLECTION else None)


def test_counts_each_pin_and_flags_to_python(capsys):
    rows = [{'batch_engine': 'go'}, {'batch_engine': 'to_go'}, {'batch_engine': 'python'}]
    assert script.counts(client(rows)) == {'python': 1, 'to_go': 1, 'go': 1, 'to_python': 0, 'to_python_external': 0}
    assert script.main(client(rows)) == 0
    rows.append({'batch_engine': 'to_python', 'go_batch_external': True})
    assert script.counts(client(rows))['to_python_external'] == 1
    assert script.main(client(rows)) == 1
    assert 'OPEN_BLOCKED' in capsys.readouterr().out
