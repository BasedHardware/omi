# A repeated cleanup of an empty card is not a deletion

Go removes an empty session's card from Firestore and then records that in SQL. After a restart between the two, the
next pass took the missing card for an owner's deletion. `endLost` in `sessionstore` now sends such a session to
recovery, which looks for the records a real deletion leaves. A pass that cannot read them waits.
See `session_lost_discard_test.go`.
