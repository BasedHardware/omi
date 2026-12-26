from types import SimpleNamespace
from unittest.mock import patch

from routers.listen.receiver import ListenReceiver


def test_image_chunk_cleanup_respects_interval_and_ttl():
    limits = SimpleNamespace(image_chunk_cleanup_interval=5, image_chunk_ttl=60)
    receiver = ListenReceiver.__new__(ListenReceiver)
    receiver.host = SimpleNamespace(limits=limits)
    receiver.image_chunks = {'expired': {'created_at': 39}, 'fresh': {'created_at': 41}}
    receiver.last_image_chunk_cleanup = 95

    with patch('routers.listen.receiver.time') as clock:
        clock.time.side_effect = [99, 100]
        receiver._cleanup_expired_image_chunks()
        assert 'expired' in receiver.image_chunks
        receiver._cleanup_expired_image_chunks()
    assert list(receiver.image_chunks) == ['fresh']
    assert receiver.last_image_chunk_cleanup == 100
