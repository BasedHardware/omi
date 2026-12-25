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

Nothing else changes for an owner who is not parked: there the next pass comes within minutes, before the sweep.
There is no switch; revert to undo. Checked by `tests/unit/test_conversations_v3_head_set_aside.py`.
