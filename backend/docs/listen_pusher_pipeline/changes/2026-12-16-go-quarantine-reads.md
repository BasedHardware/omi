# Go pre-pairing quarantine reads

Either the Boolean `pre_pairing_quarantined` set to true or the exact
`home_hidden_reason` value `pre_account_untrusted_capture` excludes a row from
Go conversation reads and [playback](../audio-custody-and-playback.md#conversation-playback-artifact).
The worker checks the owner and source recordings in its transaction.
No flag or routing change. The Go emulator tests `TestQuarantineCollection`,
`TestQuarantineAuthority` and `TestQuarantinePlayback` exercise both markers.
