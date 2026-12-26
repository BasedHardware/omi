# A closed window behind the lease's pointer is not loaded with every pass

The builder lease keeps `open_id`, the window that was open at the last commit, and every pass loads it first.
Only a commit moves it. When an owner parks with a window open, the self-heal sweep closes that window once it
has been quiet for a while and writes its notes, and the lease goes on pointing at it.

From then on every pass loaded this old card and everything that touches it, whatever recording it was about. That
counted against the budgets of every seed. It also hid the head of the backlog: a head is named only when the pass
loaded nothing beside it, so the rules that set a head aside never ran, and the owner stayed parked for good. On
2026-12-25, about a third of the parked owners pointed at a closed window, and none of the other owners checked did.

While the owner is parked, `load()` now takes the window behind `open_id` only if it is still open, provisional or being
finished. A closed one is loaded the way every other closed card is: when a recording that is owed claims it or lies next
to it in time. It is not decoded otherwise, so a transcript that cannot be read any more does not keep a parked owner parked.
The next commit of a normal pass drops the pointer. Kept, it would be loaded again as soon as that commit ends the
park, and would park the owner after every commit. A commit made for a card the owner opens ends the park and keeps the
pointer, so the owner can park once more; an unreadable closed window parks that owner as a normal refusal does. A
transcript stored in parts is read after `load()`; one that cannot be read there still fails the pass without a park.

For an owner who is not parked nothing changes: the next pass loads the closed window once more, settles its Home fields
as a finished card and drops the pointer. A parked owner's window misses that one step. If it holds only a few words, it
can stay listed on Home until one of its recordings is owed again. And a recording that starts next to a long one still
owed can get its own card, because the old card's stored end is earlier than that recording's.

There is no switch; revert to undo. Checked by `tests/unit/test_conversations_v3_head_set_aside.py`.
