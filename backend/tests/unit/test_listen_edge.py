import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.datastructures import Headers

from routers.listen.edge import DECODE_FAILED, GAP, TINY, EdgeProtocolError, decode_batch, trusted_peer

VECTORS = Path(__file__).resolve().parents[3] / 'backend-go/docs/contracts/testdata/listen-edge-v1/audio_batch'


@pytest.mark.parametrize('path', sorted(VECTORS.glob('*.json')), ids=lambda path: path.stem)
def test_audio_batch_contract(path):
    vector = json.loads(path.read_text())
    wire = bytes.fromhex(vector['hex'])
    if 'error' in vector:
        with pytest.raises(EdgeProtocolError, match=f"^{vector['error']}$"):
            decode_batch(wire)
        return

    actual = decode_batch(wire)
    expected = vector['batch']
    assert actual.seq == expected['seq']
    assert actual.rate == expected['rate']
    assert bool(actual.flags & GAP) == expected['flush_reason_gap']
    assert bool(actual.flags & TINY) == (expected['kind'] == 'tiny')
    assert bool(actual.flags & DECODE_FAILED) == (expected['kind'] == 'decode_failed')
    assert len(actual.frames) == len(expected['frames'])
    for frame, want in zip(actual.frames, expected['frames']):
        assert frame.raw.hex() == want['raw_hex']
        assert frame.claim.decode() == want['claim']
        assert frame.pcm.hex() == want['pcm_hex']
        assert frame.receipt == want['recv_unix_ns'] / 1e9
    if expected['vad']:
        assert actual.first_window == expected['vad']['first_window_sample']
        assert actual.probabilities == tuple(expected['vad']['probs'])
    else:
        assert not actual.probabilities


def test_edge_peer_requires_a_direct_connection_from_a_configured_pod(monkeypatch):
    def request(peer, **headers):
        return SimpleNamespace(client=SimpleNamespace(host=peer), headers=Headers({'x-omi-edge': 'lep1', **headers}))

    monkeypatch.setenv('LISTEN_EDGE_TRUSTED_CIDRS', '10.4.0.0/24 fd00::/64')
    monkeypatch.setenv('LISTEN_EDGE_ENABLED', '1')
    assert trusted_peer(request('10.4.0.10'))
    assert trusted_peer(request('fd00::21'))
    assert not trusted_peer(request('192.0.2.10'))
    assert not trusted_peer(request('10.4.0.10', **{'x-omi-via-lb': ''}))
    assert not trusted_peer(request('10.4.0.10', **{'x-forwarded-for': '10.4.0.21'}))
    monkeypatch.setenv('LISTEN_EDGE_ENABLED', 'false')
    assert not trusted_peer(request('10.4.0.10'))
