# Hidden speech is erased when its term is over

Two rules hide speech of a deleted conversation: Go for [late sound](../sync-and-recovery.md#late-sound-of-a-deleted-conversation),
the builder for [a second recording](../deleted-copies.md). Both now keep it for the same time: 30 days from the
deletion, and never less than 14 days from the moment it was hidden. In that time one operator command brings it back.
Then it is erased.

- Go erases the row of `hidden_speech` and its copy of the sound. The builder's sweep cuts the time out of the
  recording, as the owner's own deletion of one conversation does, and has a recording that shows nothing erased.
- An owner who turns cloud sync off gives up the surely deleted part a second time, and one with E2EE is shown none of
  it again. That part is cut without waiting for the term, and the recording goes when nothing else of it waits.
- Under a legal hold nothing goes, and it is asked again every day.
- Operators keep a list of accounts that no timer erases, and send it with `omi-support-ops timed-erasure-keeps send`.
  Without a list from the last three days nobody's speech is erased by a timer. What an owner asks for waits for neither
  the term nor the list.
- The builder waits for Go: words that Go hid later in the same time have their own 14 days.
- A command that comes at the last moment wins, also when it stopped half way: Go ends a term an hour late, and both read
  the deletions again before they erase.

No flag. The term erases nothing in the first 14 days after its release, and nothing before the first list is sent.
