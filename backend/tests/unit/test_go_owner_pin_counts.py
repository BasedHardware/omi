"""The pre-open owner pin count reports every state, with ages for to_python (SCA-10339)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from scripts import go_owner_pin_counts as script


class Query:
    def __init__(self, rows, filters=()):
        self.rows, self.filters = rows, filters

    def where(self, *, filter):
        return Query(self.rows, self.filters + ((filter.field_path, filter.value),))

    def select(self, fields):
        return self

    def stream(self):
        now = datetime.now(timezone.utc)
        return [
            SimpleNamespace(update_time=now - timedelta(hours=age), to_dict=lambda c=c: c)
            for age, c in ((0.5, {}), (30, {'go_batch_handback_cursor': 'x'}), (100, {}))
        ]

    def count(self, alias):
        matching = [r for r in self.rows if all(r.get(k) == v for k, v in self.filters)]
        return SimpleNamespace(get=lambda: [[SimpleNamespace(value=len(matching))]])


def client(rows):
    owners = Query(rows)
    return SimpleNamespace(
        collection=lambda name: (
            SimpleNamespace(document=lambda key: SimpleNamespace(parent=owners))
            if name == 'batch_pipeline_prod_owners'
            else None
        )
    )


def test_counts_each_pin_and_ages_the_parked_owners(capsys):
    rows = [{'batch_engine': 'go'}, {'batch_engine': 'to_go'}, {'batch_engine': 'python'}]
    assert script.counts(client(rows)) == {'python': 1, 'to_go': 1, 'go': 1, 'to_python': 0, 'to_python_external': 0}
    assert script.main(client(rows)) == 0
    rows.append({'batch_engine': 'to_python', 'go_batch_external': True})
    assert script.counts(client(rows))['to_python_external'] == 1
    assert script.main(client(rows)) == 0
    assert script.parked_ages(client(rows)) == {'<1h': 1, '1-6h': 0, '6-24h': 0, '1-3d': 1, '>3d': 1, 'with_cursor': 1}
    assert 'age since last write' in capsys.readouterr().out
