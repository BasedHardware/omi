[Stamped playback reads](../audio-custody-and-playback.md#conversation-playback-artifact) log one cause on merge failure
(`not_found`, `generation_changed`, `storage_error`, or `decode_failed`) without source identifiers or exception text.
Storage calls, retries and the caller's exception are unchanged. No flag or metric was added.
[Regression tests](../../../tests/unit/test_stamped_playback_source_log.py) cover the four causes, redaction and fallback order.
