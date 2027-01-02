# Send recognition hints in the request body

Desktop dictation can send the same hints with PCM or in the opening WebSocket
message. Deploy server support first, then update clients. There is no rollout
flag. Released clients keep the existing query format.

[Wire format](../live-listen.md#desktop-recognition-hints) and
[synthetic route tests](../../../tests/unit/test_desktop_transcribe.py) cover
precedence, audio boundaries, invalid messages and legacy clients.
