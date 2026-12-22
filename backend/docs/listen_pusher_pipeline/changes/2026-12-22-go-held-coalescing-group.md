# A coalescing group closes on Go's receipt

A Go handback can store Go's receipt at the content id of an upload that Python
also holds in a coalescing group. The group's drain then gets Go's handle and
fails, because `finish` requires a Python intake with units. It retried about
every two minutes and kept the owner's quota slot, so `begin_go_handoff` refused
that owner a new move to Go.

An individual drain now skips a member whose ledger row is a Go receipt
(`go_session_receipt` or `owner_cancelled`) and closes the group on that handle.
It creates no Python work and does not change the ledger row. The held copy of the
audio is left as it is, with no expiry: deleting it needs its own decision. A status poll with the
original Python handle reads Go's status. A merged group is unchanged.
