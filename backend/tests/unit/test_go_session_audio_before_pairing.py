"""No playable audio is kept of a Go Batch recording that is hidden as from before pairing."""

import pytest

from tests.unit.test_go_session_audio import KEYS, save, world  # noqa: F401
from utils.batch_pipeline import go_session_audio

FLAG = {'pre_pairing_quarantined': True}
REASON = {'home_hidden_reason': 'pre_account_untrusted_capture'}
HIDDEN = {**FLAG, **REASON, 'home_hidden': True, 'home_list_visible': False, 'terminal_no_derived_effects': True}


@pytest.mark.parametrize('mark', [HIDDEN, FLAG, REASON, {**HIDDEN, 'recording': True}, {**HIDDEN, 'v3_derived': True}])
@pytest.mark.parametrize('cloud_sync', [True, False, None])
def test_a_recording_with_the_mark_is_not_saved(world, mark, cloud_sync):  # noqa: F811
    world.row.update(mark, private_cloud_sync_enabled=cloud_sync)
    before = dict(world.row)
    alerted = go_session_audio.PIECES.labels('row_sync_off')._value.get()
    for options in ({'dry_run': True}, {}):
        assert save(**options) == {'row_sync_off_before_pairing': 1, 'row_sync_off': 1}
        assert (world.stored, world.fetches, world.projected, world.row) == ({}, [], [], before)
    assert world.states == dict.fromkeys(KEYS, 'row_sync_off') and world.finished == 1
    assert go_session_audio.PIECES.labels('row_sync_off')._value.get() == alerted


@pytest.mark.parametrize(
    'other', [{}, {'pre_pairing_quarantined': False}, {'home_hidden': True, 'home_hidden_reason': 'x'}]
)
def test_a_recording_without_the_mark_is_saved(world, other):  # noqa: F811
    world.row.update(other)
    assert save() == {'stored': 2, 'saved': 1}
    assert len(world.stored) == 2 and world.states == dict.fromkeys(KEYS, 'saved')


def test_a_recording_that_is_shown_again_is_saved_with_its_next_save(world):  # noqa: F811
    world.row.update(HIDDEN)
    save()
    world.row.update(pre_pairing_quarantined=False, home_hidden=False, home_hidden_reason=None)
    assert save() == {'stored': 2, 'saved': 1}
