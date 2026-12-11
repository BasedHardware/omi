# Request: a scan whose tie-break follows the direction of its last order

To: the owner of `internal/platform/docstore`. From: `gp-16-actionitems`.

**Need.** `Tx.ScanChildren` always appends `__name__ ASC`. For a scan ordered by a field
descending, Firestore's own implicit tie-break is `__name__ DESC`, and that is the order the
composite indexes Python's queries use were built for.

**Where it bites.** The date-filtered list: `created_at` range ordered `created_at DESC`
(`backend/database/action_items.py:508-560`). Go's scan asks for `created_at DESC, __name__ ASC`,
which needs a composite index Python never created (`completed ASC, created_at DESC, __name__ ASC`
and the conversation variants).

**Ask.** Either let the scan's tie-break follow the last order's direction, or state in the
docstore README that a descending scan needs its own index so the index is added to
`firestore.indexes.json` with this unit.

**Until it lands.** The emulator needs no index, so `TestListFiltersByConversationAndByDateRange`
passes there. Against real Firestore the date-filtered list would fail with a missing-index
error; it is one of the reasons the unit is a draft.
