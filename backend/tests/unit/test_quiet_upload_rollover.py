"""Two completed recognitions count as processed audio, even without usable words."""

from utils.batch_pipeline import late_rollover


def test_quiet_upload_is_heard_while_provider_failure_is_pending(monkeypatch):
    pieces = [
        {'key': 'quiet', 'start': 0, 'end': 30, 'state': 'no_words'},
        {'key': 'failed', 'start': 30, 'end': 60, 'state': 'failed'},
    ]
    monkeypatch.setattr(late_rollover, '_pieces', lambda *_: pieces)
    heard, waiting = late_rollover._go_pieces(None, ['recording'], 0, 60)
    assert heard == {'quiet': (0, 30)}
    assert waiting == {'failed': (30, 60)}
