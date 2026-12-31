import json
from pathlib import Path
from utils.conversations import recording_state


def test_all_checkpoints(monkeypatch):
    monkeypatch.setenv('GO_RECORDING_STATE_READS', 'true')
    fixture = Path(__file__).resolve().parents[3] / 'backend-go/internal/recording/states.json'
    with fixture.open(encoding='utf-8') as stream:
        cases = json.load(stream)
    assert len(cases) == 10
    for checkpoint, step in cases.items():
        row = {'go_recording_state': checkpoint}
        wire = recording_state.project(row)
        assert wire.get('home_step', '') == step
        assert wire.get('allowance_held', False) == (checkpoint == 'held')
        if checkpoint == 'held':
            assert wire['transcription_admission'] == 'allowance_held'
        if checkpoint == 'failed':
            assert wire['status'] == 'completed' and wire['tile_state'] == 'failed'
    monkeypatch.setenv('GO_RECORDING_STATE_READS', 'false')
    row = {'go_recording_state': 'failed', 'status': 'processing'}
    assert recording_state.project(row) is row
