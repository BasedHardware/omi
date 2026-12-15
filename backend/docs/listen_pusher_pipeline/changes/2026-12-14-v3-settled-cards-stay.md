# A card that has been on Home for more than a day stays there

Late audio, or a stuck receipt that is released, rebuilds the window it belongs to. The rebuild judged the card
again with the junk rules of December 3 to 9, so a titled card the person had seen on Home for days could vanish.

`visibility.keep_settled` runs last in a builder pass, after every Home rule. The rules judge each card as before.
If they would hide a settled card, its stored `home_hidden`, `home_hidden_reason` and `kind` come back. A card is
settled when its stored row is all of these:

- a completed automatic v3 conversation (`status == 'completed'`, no notes owed via `v3_process_pending` or
  `v3_backfill_process_pending`, no manual End, not open, not unlocked) that Home lists, by Home's own predicate
  `is_visible_conversation`;
- titled, and the title is not a placeholder such as "Unclear speech";
- on Home for more than 24 hours by wall-clock settlement age across every present stamp (`summary_completed_at`,
  `v3_first_title_at`, `terminal_family_at`) and ended more than 24 hours ago. Unstamped `backfilled` rows count as
  fresh; older non-backfilled rows lacking all three stamps fall back to `finished_at`. Missing, naive, malformed or
  reversed times count as fresh, so offline-sync and backfilled cards written minutes ago from older audio are still
  judged fresh.

`visibility.neighbour_patches` (a full card lands beside a stored short this pass does not plan) uses the same test.

Two settled cards still leave Home as before:

- one with no words left after the rebuild;
- one with at least half of its words on other listed cards at the same recorded time. The code compares
  the card's lines with the lines of overlapping listed cards: the same line (`planner.present_in`), or the same
  run of six or more words under other line breaks (`sync_repeats.hide`). Of two settled copies, the wordier one
  stays.

The rule never shows a card that is stored hidden, and it changes no title, summary or transcript. It owes no notes
pass and no conversation-created delivery. It reads no extra documents: the prior rows are the ones the pass
already loaded.

Not covered: a re-derive offers its rows as open windows without a title, so they are judged as fresh; a row that
gets a new id has no stored card to compare with; cards already hidden stay hidden; a copy whose text differs, or
whose clock is more than about ten seconds off without eight-word anchors that agree, is not seen as a copy.

Counter: `event=v3_settled_card_kept path=rebuild|neighbour rows=N`. Rollback: set
`CONVERSATIONS_V3_KEEP_SETTLED_CARDS=off` on the reconcile services. The next rebuild then judges the card as before.

Tests: `test_conversations_v3_settled_cards.py` and the scenario `home_settled_card_keeps_its_place`.
