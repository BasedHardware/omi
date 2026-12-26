"""A save that cannot start says why, and one that starts finds the copies workerd has renewed meanwhile."""

from google.api_core.exceptions import ServiceUnavailable
import pytest

from models.conversation_enums import ConversationStatus
from tests.unit.test_go_session_audio import KEYS, save, world  # noqa: F401
from tests.unit.test_go_session_audio_before_pairing import HIDDEN, _cards


def _fail(*_args, **_options):
    raise ServiceUnavailable('no answer')


def test_a_recording_without_a_place_says_so(world):  # noqa: F811
    world.row.update(capture_time_trust='untrusted', v3_pending=True)
    assert save(dry_run=True) == {'unplaced': 1} and world.waits == []
    assert save() == {'unplaced': 1} and world.waits == ['unplaced']
    world.row.update(v3_pending=False)
    assert save() == {'stored': 2, 'saved': 1} and world.waits == ['unplaced']


def test_cards_that_cannot_be_read_say_so(world, monkeypatch):  # noqa: F811
    _cards(world, ('dark', 1, 2), ('light', 11, 12), dark=HIDDEN, light={})
    with monkeypatch.context() as failing:
        failing.setattr(world.client, 'get_all', _fail)
        with pytest.raises(ServiceUnavailable):
            save(dry_run=True)
        assert world.waits == []
        with pytest.raises(ServiceUnavailable):
            save()
    assert world.waits == ['cards_unread'] and world.finished == 0
    save()
    assert world.waits == ['cards_unread'] and world.finished == 1


@pytest.mark.parametrize(
    'user, row',
    [
        ({'private_cloud_sync_enabled': False}, {}),
        ({'data_protection_level': 'e2ee'}, {}),
        ({}, {'data_protection_level': 'e2ee'}),
        ({}, HIDDEN),
        ({}, {'status': ConversationStatus.merging.value}),
    ],
)
def test_nothing_that_may_not_be_saved_waits_for_a_renewal(world, user, row):  # noqa: F811
    world.row.update(capture_time_trust='untrusted', v3_pending=True, **row)
    world.user.update(user)
    save()
    assert world.waits == [] and world.stored == {}


def test_a_renewed_copy_is_saved(world):  # noqa: F811
    world.renewed[world.name(KEYS[0])] = (9, {'renewed_from': '7'})
    assert save(dry_run=True) == {'stored': 2, 'saved': 1}
    assert save() == {'stored': 2, 'saved': 1} and world.states == dict.fromkeys(KEYS, 'saved')


@pytest.mark.parametrize('metadata', [None, {}, {'renewed_from': '6'}, {'other': '7'}])
def test_another_copy_under_the_name_is_not_taken_for_it(world, metadata):  # noqa: F811
    world.renewed[world.name(KEYS[0])] = (9, metadata)
    assert save(dry_run=True) == {'staged_missing': 1, 'stored': 1, 'saved': 1}
    assert save() == {'staged_missing': 1, 'stored': 1, 'saved': 1}
