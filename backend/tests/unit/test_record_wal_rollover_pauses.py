from types import SimpleNamespace
import pytest


from utils.batch_pipeline.record_wal_alignment import Packet
from utils.batch_pipeline.record_wal_duplicate import rollover_qualifier
from utils.batch_pipeline.record_wal_packet_diff import diff

ROOT = '00000000-0000-0000-0000-000000000001'


def claim(name, **changes):
    return (
        dict(
            name=name,
            capture_root=ROOT,
            clock_epoch=0,
            source_frame_start=1,
            frame_count=10,
            rate_hz=16000,
            codec='opus',
            channel='mono',
        )
        | changes
    )


@pytest.mark.parametrize('split, allowed', [(7, True), (8, True), (12, False)])
def test_every_pack_needs_its_own_anchor(split, allowed):
    # Moving the boundary can leave a pack with only repeated packets.
    wal = [Packet(digest, 960, i * 960, 40, (ROOT, 0, i + 1)) for i, digest in enumerate('1111234567899999')]
    runs = [wal[:split], wal[split:]]
    covered = {(r, p) for r, run in enumerate(runs) for p in range(len(run))}
    versions = [(SimpleNamespace(metadata={'capture_session_id': 'one'}), None, run) for run in runs]
    budget = SimpleNamespace(timeout=lambda _: None)
    qualify = rollover_qualifier({'qa': claim('qa', frame_count=len(wal))}, runs, covered, versions, budget)
    result = diff([('qa', 0, wal)], runs, budget.timeout, covered, qualify=qualify)
    assert result.state == ('matched' if allowed else 'not_attested')
