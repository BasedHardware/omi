# Late sound of a deleted conversation makes no new one

A deleted conversation could come back. Its sound was still in a queue, or a phone found a lost copy and sent it
days later. The upload named no conversation, so nothing connected it with the deletion, and its words made a new
card. The next app version returns lost recordings to the upload queue, which makes this more likely.

Go now compares words with the time their owner deleted, when it writes them. The rule, its limits and its counters are
in [Late sound of a deleted conversation](../sync-and-recovery.md#late-sound-of-a-deleted-conversation).

- The check runs at publication and not at admission, because a deletion can arrive while sound waits. The sound is
  transcribed first: without words there would be nothing to bring back later. Sound that is wholly deleted is not
  charged.
- Hidden words move to a table of their own, `hidden_speech`, with a copy of their sound. In the session log a chunk ends
  with its session, and a session can end in ways that no person asked for, such as a merge.
- When the person deletes the conversation that such sound was uploaded to, the words hidden from it are erased too. That
  is one command, and only the delete routes give it. A merge, a clean-up or a missing conversation does not.
- Go writes a session's words again whenever more of its sound arrives. So it compares each chunk once, when its words
  are first shown. A later deletion takes no words from a conversation that is already shown.
- Where the end of a deleted conversation is unknown, the words may have been deleted. They are hidden too, and counted
  apart. New marks store the end and the device, so this fades with older deletions. Where only the device is unknown
  the words are shown: hiding another recording would be worse than an extra card.
- The saved playable audio leaves the hidden time out.
- At the person's request an operator can show hidden sound again (`late-sound show`), as a conversation of its own. A
  separate policy sets how long it is stored.
- The staging bucket deletes by age, so workerd gives the copies of hidden sound a new age every three days while they
  wait. The bucket's rule is not changed: a longer one would keep everybody's audio longer.
- The Python engine is not changed. Its records of one upload expire in several places, so words hidden there could
  not always be brought back.
- An ordinary upload costs one more query when it is transcribed and one when its words are first shown, usually empty
  ones.
- The two tables come from a migration that Release applies by hand, and servers are installed from main many times a day.
  So they run without the tables, as before, and begin to hide when the tables are there. The tables come last: an
  earlier backend does not send the person's deletion on. The full migration applies every file that is missing, so it
  passes over this one until a change of its own takes it off `held_migrations.txt`.

No flag. No data is rewritten: conversations that already came back stay as they are.
