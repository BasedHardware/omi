# A closed window behind the lease's pointer is not loaded with every pass

The builder lease keeps `open_id`, the window that was open at the last commit, and every pass loads it first.
Only a commit moves it. When an owner parks with a window open, the self-heal sweep closes that window once it
has been quiet for a while and writes its notes, and the lease goes on pointing at it.

From then on every pass loaded this old card and everything that touches it, whatever recording it was about. That
counted against the budgets of every seed. It also hid the head of the backlog: a head is named only when the pass
loaded nothing beside it, so the rules that set a head aside never ran, and the owner stayed parked for good. On
2026-12-25, 27 of 90 parked owners pointed at a closed window, and none of 168 others did.

`load()` now takes the window behind `open_id` only while it is open or provisional. A closed one is loaded the way
every other closed card is: when a recording that is owed claims it or lies next to it in time. The pointer itself
stays until the next open window replaces it; it costs one read per pass, as before.

A closed window is not even decoded, so a transcript that cannot be read any more does not stop the owner's passes.

One thing changes for owners who are not parked. When something outside the builder closes the open window, the next
pass used to load it once more and settle its Home fields as a finished card. Now those fields stay as they are until
one of its recordings is owed again, as for every other card closed outside the builder. A window of only a few words
can so stay hidden as a conversation instead of as a short one, and a short card beside a full one can stay listed.

There is no switch; revert to undo. Checked by `tests/unit/test_conversations_v3_head_set_aside.py`.
