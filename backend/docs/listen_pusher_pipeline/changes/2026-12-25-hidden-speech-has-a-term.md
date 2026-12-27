# Hidden speech is erased when its term is over

Two rules hide speech of a deleted conversation: Go for [late sound](../sync-and-recovery.md#late-sound-of-a-deleted-conversation),
the builder for [a second recording](../deleted-copies.md). Both now keep it for the same time: 26 days from the
deletion, and never less than 14 days from the moment it was hidden. In that time one operator command brings it back.
Then it is erased.

- Go erases the row of `hidden_speech` and its copy of the sound. The builder's sweep cuts the time out of the
  recording, as the owner's own deletion of one conversation does, and has a recording that shows nothing erased.
- One term for every account. No setting ends it early: a switch can be turned back, and an erasure cannot. With E2EE or
  cloud sync off the copy of the sound goes at once, as before.
- What an owner asks for waits for no term: the deletion of the conversation that the words were hidden from, of the last
  conversation of the recording, or of the account.
- Whatever is unknown erases nothing and shows nothing: a mark that is gone, words that name no deletion, and stored
  hidden time that cannot be read. Each of them is reported as late.
- Under a legal hold, or while an account waits for its deletion, nothing goes, and it is asked again every day.
- Operators keep a list of accounts that no timer erases, and send it with `omi-support-ops timed-erasure-keeps send`.
  Without a list from the last three days no timer erases anything of anybody.
- The builder waits for Go for up to three days: words that Go hid later in the same time have their own 14 days.
- A command that comes at the last moment wins, also when it stopped half way: Go ends a term an hour late, and both read
  the deletions again before they erase.
- The terms leave four days before the thirtieth. What is a day late fires the alert `omi-hidden-speech-term-late` for the
  agents, with three days left, also when the time is cut and the recording is not erased yet. The first list has to be
  sent before that.
- An erasure that has begun is never dropped. Whatever stops it puts it off for a day, and it stays late until it is done.
- Only a whole recording is erased. When another part of it is hidden much later, the term of that part can pass the
  thirtieth day of the first one: a part that came more than 16 days later, or one of a conversation that was deleted
  more than 4 days later. The alert says so before that day.
- Words that an operator opened, and that cannot be shown because the owner then turned end-to-end encryption on, wait
  without an alert. The owner asked for them. `omi_session_privacy_waiting_rows` counts them as `restore`.

No flag. The term erases nothing in the first 14 days after its release, and nothing before the first list is sent.
