"""Sound finished after the account check could not be read is stored only while the storage setting is still on."""

import asyncio
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import ServiceUnavailable

from routers.listen.receiver import _archive_only
from tests.unit.test_live_audio_hold import (  # noqa: F401
    Account,
    acknowledged,
    gate_down,
    gate_up,
    host,
    quick,
    settled,
    speak,
    stored,
    until,
    world,
)
from utils.other import live_audio_archive
from utils.other.live_audio_archive import LiveAudioArchive

pytestmark = pytest.mark.asyncio


class Setting:
    """The owner's storage setting as the database answers it."""

    def __init__(self, monkeypatch, answer=True):
        self.answer, self.reads = answer, 0
        monkeypatch.setattr(live_audio_archive.users_db, 'get_user_private_cloud_sync_enabled', self.read)

    def read(self, uid):
        self.reads += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def session(*, unavailable=True):
    h = host()
    h.request.owner_check_unavailable = asyncio.Event()
    if unavailable:
        h.request.owner_check_unavailable.set()
    return h, LiveAudioArchive(h)


async def test_switched_off_since_nothing_is_stored_or_confirmed(world, quick, monkeypatch):
    setting, account = Setting(monkeypatch, False), Account()
    h, archive = session()
    await speak(archive, 0, 3)
    await archive.leave()
    await settled(archive)
    assert setting.reads == 1
    assert not world.bucket.list_blobs('audio-outbox/')
    assert acknowledged(h) == [] and not archive.uncommitted
    assert account.delta() == {'received': 3, 'consent_off': 3}


async def test_a_waiting_transcript_receipt_is_withdrawn_with_the_sound(world, quick, monkeypatch):
    setting = Setting(monkeypatch, False)
    h, archive = session()
    await speak(archive, 0, 1)
    published = []

    async def publish():
        published.append(True)

    await archive.defer_ack('recording', publish)
    await archive.leave()
    assert setting.reads == 1 and published == []
    with pytest.raises(RuntimeError):
        await archive.defer_ack('recording', publish)


async def test_still_on_it_is_stored_and_confirmed(world, quick, monkeypatch):
    Setting(monkeypatch, True)
    h, archive = session()
    await speak(archive, 0, 3)
    await archive.leave()
    assert stored(world) == acknowledged(h) == [0, 1, 2]


@pytest.mark.parametrize('then', [True, False])
async def test_an_unreadable_setting_keeps_the_sound_until_it_can_be_read(world, quick, monkeypatch, then):
    setting = Setting(monkeypatch, ServiceUnavailable('synthetic'))
    monkeypatch.setattr(live_audio_archive, 'LEAVE_SECONDS', 0.1)
    h, archive = session()
    await speak(archive, 0, 2)
    await archive.leave()
    await until(lambda: setting.reads >= 3)
    assert archive.uncommitted and stored(world) == acknowledged(h) == []
    setting.answer = then
    await settled(archive)
    assert stored(world) == acknowledged(h) == ([0, 1] if then else [])


async def test_the_setting_is_read_again_before_each_retry(world, quick, monkeypatch):
    setting = Setting(monkeypatch, True)
    monkeypatch.setattr(live_audio_archive, 'LEAVE_SECONDS', 0.1)
    gate_up(world, 'owner')
    h, archive = session()
    await speak(archive, 0, 2)
    await archive.leave()
    assert setting.reads and archive.uncommitted
    setting.answer = False
    gate_down(world, 'owner')
    await settled(archive)
    assert stored(world) == acknowledged(h) == []


async def test_without_the_hold_a_switched_off_setting_stores_nothing(world, monkeypatch):
    monkeypatch.setenv('LIVE_AUDIO_HOLD_ENABLED', 'false')
    Setting(monkeypatch, False)
    h, archive = session()
    await speak(archive, 0, 2)
    await archive.leave()
    assert stored(world) == acknowledged(h) == [] and not archive.uncommitted


async def test_an_ordinary_session_reads_nothing_more(world, quick, monkeypatch):
    setting = Setting(monkeypatch, False)
    h, archive = session(unavailable=False)
    await speak(archive, 0, 2)
    await archive.leave()
    assert setting.reads == 0 and stored(world) == [0, 1]


@pytest.mark.parametrize(
    'unavailable, storage, expected', [(True, True, True), (True, False, False), (False, True, False)]
)
async def test_pusher_gets_no_late_sound_it_could_store(unavailable, storage, expected):
    request = SimpleNamespace(owner_check_unavailable=asyncio.Event())
    if unavailable:
        request.owner_check_unavailable.set()
    assert _archive_only(SimpleNamespace(request=request, private_cloud_sync_enabled=storage)) is expected
