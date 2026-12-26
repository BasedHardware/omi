# A second recording no longer brings a deleted conversation back

A deleted conversation could come back from another recording of the same minutes. The pendant had two connections at
the same time, or its own copy was uploaded, and the deletion cut only the recording the conversation was built from.
The next builder pass over the other one made the conversation again. The same happened when the Python engine placed an
upload after the deletion.

The builder now compares lines that no conversation shows yet with the time their owner deleted. The rule and its limits
are in
[Another recording of a deleted conversation](../deleted-copies.md).

- The words are left out while a pass plans, and not at the deletion. A cut at the deletion would have erased the second
  recording with the first, and it cannot see words that are transcribed later.
- One operator command (`late-sound show`) brings the speech back at the person's request. A separate policy sets how
  long it is kept. A recording with hidden speech carries `v3_hides_speech`.
- When the owner deletes the last conversation a recording shows, or the account, its hidden speech is erased with it.
- Conversations that already came back stay as they are: a line that a conversation shows is never taken from it.
- Without proof that both recordings have the same sound (same device, same `source`, trusted clocks) the speech is
  shown. Recordings with an untrusted clock are not compared, so their conversations can still come back.
- An account's move to v3 is not compared: it converts conversations the person already sees.

No flag. No data is rewritten.
