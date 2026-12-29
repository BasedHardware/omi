# Clear correction history when a conversation is deleted

A cascade clears Review history attributed to the conversation under the account's memory deletion gate.
Conversation-only deletes and merges keep their scope. A hold defers the cascade. The app and developer
API keep their existing wire contracts.

A transferred correction follows its current anchor. A source question follows a redirect only when the
delete claimed the source and excluded other living owners at every hop. A manual merge can remove the
source without a redirect. Its question stays undecided, as do mixed receipts. Logs contain totals only.

The request scans up to eight pages of sixteen documents within a half-second scan budget. The accepted
delete runner continues from the last complete page on the existing erasure job. Each write checks the
document version. A changed page is read again before deciding which receipts to clear.

See the [cascade cases](../../../tests/integration/test_review_history_cascade.py) and
[scope cases](../../../tests/integration/test_correction_history_emulator.py).
