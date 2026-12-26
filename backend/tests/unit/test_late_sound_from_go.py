"""Late sound of a deleted conversation that Go writes before it has the tables of hidden words.

``TestTheBuilderGetsLateSoundWithoutTheTables`` in backend-go holds the fixture to what Go writes.
"""

import json
from pathlib import Path

import pytest

from tests.unit.fixtures.deleted_copies_owner import FIRST, OTHER, at, cards_after, delete, owner  # noqa: F401

WRITTEN = Path(__file__).parents[3] / 'backend-go/cmd/workerd/testdata/late_sound_without_tables.json'


def _from_go():
    """The recording as Go wrote it, ten seconds of a phone at 100 s."""
    row = json.loads(WRITTEN.read_text())
    row = json.loads(WRITTEN.read_text().replace(row['id'], OTHER[-1]))
    row = {key: at(value['at']) if isinstance(value, dict) and 'at' in value else value for key, value in row.items()}
    # Stored compressed, and marked for the builder at the time of the write.
    return {
        **row,
        'uid': 'u',
        'transcript_segments': row.pop('transcript'),
        'transcript_segments_compressed': False,
        'v3_pending_since': at(4000),
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('deletion', 'shown'),
    [
        ({}, []),
        ({'late_sound_shown_at': at(4000)}, [(101, 109)]),
        ({'client_device_id': 'ios_99999999'}, [(101, 109)]),
    ],
    ids=['hidden', 'shown again by an operator', 'a deletion on another device'],
)
async def test_the_builder_hides_what_go_could_not(owner, monkeypatch, deletion, shown):  # noqa: F811
    late = _from_go()
    delete(owner, 90, 140, **{'client_device_id': late['client_device_id'], **deletion})
    owner.rows[FIRST]['client_device_id'] = late['client_device_id']
    assert list(await cards_after(owner, monkeypatch, late)) == shown
    assert (owner.rows[OTHER].get('v3_hides_speech') is True) is (shown == [])
