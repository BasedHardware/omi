"""The worker stage judges only the rows its own unit made, not rows the case seeded."""

import asyncio
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from testing.replay_harness.manifest import load_case
from testing.replay_harness.stages.batch_unit import SEGMENT, BatchUnit
from testing.replay_harness.stages.worker import WorkerDriver

FIXTURES = Path(__file__).resolve().parents[2] / 'testing/replay_harness/fixtures'


class Collection:
    """The few Firestore calls ``seed_case`` and ``BatchUnit.keys`` make, over one dict of paths."""

    def __init__(self, tables, path):
        self.tables, self.path = tables, path

    def document(self, key):
        table = self.tables[self.path]
        return SimpleNamespace(
            set=lambda value: table.__setitem__(key, value),
            get=lambda: SimpleNamespace(to_dict=lambda: table[key]),
            collection=lambda name: Collection(self.tables, f'{self.path}/{key}/{name}'),
        )

    def stream(self):
        return [SimpleNamespace(id=key) for key in self.tables[self.path]]


@pytest.mark.parametrize(
    'made,reason',
    [
        ([SEGMENT], None),
        ([SEGMENT, 'synthetic-second-unit'], 'worker:duplicate_unit'),
        ([], 'worker:duplicate_unit'),
    ],
)
def test_seeded_rows_are_not_counted_as_the_units_own(monkeypatch, made, reason):
    tables = defaultdict(dict)
    client = SimpleNamespace(collection=lambda name: Collection(tables, name))
    environment = SimpleNamespace(
        store=SimpleNamespace(client=client, namespace='replay'),
        harness=SimpleNamespace(seed_user=lambda name: name),
    )
    case = load_case(FIXTURES / 'worker-control')
    seeded = {'earlier-1': {'state': 'committed'}, 'earlier-2': {'state': 'committed'}}
    case = replace(case, corpus={**case.corpus, 'jobs': seeded, 'results': seeded})

    async def run(self, stage, events):
        for table in ('jobs', 'results'):
            tables[f'replay_{table}'].update({key: {} for key in made})

    monkeypatch.setattr(BatchUnit, 'run', run)
    monkeypatch.setattr(BatchUnit, 'job', lambda self: {'state': 'committed', 'attempt': 1})

    result = asyncio.run(WorkerDriver().run(case, environment))

    assert len(tables['replay_jobs']) == 2 + len(made)
    assert (result.details['units'], result.details['log_rows']) == (len(made), len(made))
    assert (result.status, result.reason) == (('stopped', reason) if reason else ('pass', None))
