from config import record_wal_packet_diff as config
from utils.batch_pipeline.record_wal_alignment import Packet, index_live, packet_diff


def packets(digests, start=0):
    return [Packet(digest, 960, start + i * 960, 20) for i, digest in enumerate(digests)]


def compare(wal, live):
    def check(_):
        pass

    return packet_diff(wal, live, index_live([live], check), check)


def test_extends_unique_anchor_through_repeated_edges():
    wal = packets('aaaabcdeeee')
    live = packets('zaaaabcdeeeez', start=96_000)
    missing, matches = compare(wal, live)
    assert missing == []
    assert list(sorted(matches.values())) == list(range(1, len(wal) + 1))


def test_reports_unmatched_runs_and_does_not_bridge_live_gap():
    wal = packets('aaaabcdzz')
    live = packets('aaaabcd') + packets('zz', start=10 * 960)
    missing, matches = compare(wal, live)
    assert missing == [(7, 9)]
    assert set(matches) == set(range(7))


def test_duplicate_anchor_refuses_even_with_other_unique_anchors():
    wal = packets('abcdefg')
    live = packets('abcdefgzzzabcd')
    assert compare(wal, live) == ([(0, 7)], {})


def test_conflicting_unique_anchors_refuse():
    wal = packets('abcdefg')
    live = packets('defgzzabcdef')
    assert compare(wal, live) == ([(0, 7)], {})


def test_unanchored_repeated_packets_never_prove_coverage():
    assert compare(packets('aaaaaaaa'), packets('aaaaaaaa')) == ([(0, 8)], {})


def test_rollout_defaults_to_sync_shadow_with_same_cohort_in_enforce(monkeypatch):
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.delenv('RECORD_WAL_PACKET_DIFF_MODE', raising=False)
    users = [f'synthetic-{index}' for index in range(100)]
    shadow = {uid for uid in users if config.mode(uid) == 'shadow'}
    assert 0 < len(shadow) < len(users)
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    assert {uid for uid in users if config.mode(uid) == 'enforce'} == shadow
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'off')
    assert all(config.mode(uid) == 'off' for uid in users)
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    monkeypatch.setenv('K_SERVICE', 'backend')
    assert all(config.mode(uid) == 'off' for uid in users)
