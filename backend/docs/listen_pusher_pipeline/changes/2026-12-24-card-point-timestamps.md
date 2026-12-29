# Preserve notes for fully covered conversations

[Card visibility](../audio-custody-and-playback.md) accepts a word with equal start and end
strictly inside a continuously authorized card. Previously a single such word hid the
title and notes on detail and shared reads. Gaps, deletion cuts and unavailable sources
still use strict interval filtering. No flag or data rewrite is needed.
See `tests/unit/test_card_interval_projection.py` for route regressions.
