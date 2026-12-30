# Leave an unreadable conversation out of the list and count it

Home and search validate each item as part of the response. A rejected item leaves the storage
offset, cursor and read budget intact. Readers that look up speakers first check that loaded
speech is a list of segment objects. A compact card can still omit unloaded speech.

For account exports, unreadable inline speech leaves a gap marked by `export_complete: false`.
The existing lossless encoding of legacy binary values and strict failures on protected data still apply.
The app detail route is unchanged. There is no new switch or data rewrite.

See the [omission alert runbook](../../runbooks/real-traffic-journeys.md) and the
[emulator cases](../../../tests/integration/test_conversation_list_bad_row.py).
