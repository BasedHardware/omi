# Resolve claimed sources whatever their visibility

[V3 playback](../audio-custody-and-playback.md#conversation-playback-artifact) follows the card's claim when
a source becomes visible. The resolver applies the same recording disclosure checks to both kinds of source.
The existing snapshot fingerprint distinguishes an available piece from an absent one, so no cache migration
or flag is needed. [Regression tests](../../../tests/unit/test_v3_claimed_source.py) cover both paths.
