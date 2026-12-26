# A smaller builder page grows back (2026-12-26)

**Problem.** When a full page of waiting recordings does not fit, the builder tries 8, then 1, and the size that worked
stays on the owner's lease. It was only cleared when that size held the whole backlog. After one crowded pass, an owner
with thousands of waiting recordings was served one recording per pass, about 180 an hour, and today's conversations
waited behind all the old ones.

**Change.** The lease also keeps when the size was last set (`v3_bounded_pending_at`). After 30 minutes one pass tries the
next larger size: 1, then 8, then the full page of 32. A commit at the larger size saves it.

- A larger size that does not load falls back inside the same pass, as after a full page.
- One that loads and cannot be saved parks the owner for the first backoff step (5 minutes). The retry takes one
  recording, as before.
- In both cases the next try is 30 minutes later.
- A size saved before this change has no time. The next commit adds it, so the first larger try comes 30 minutes later.

**Unchanged.** The order of the recordings, every size limit, the set-aside rules and the daily allowance.

**Way back.** Revert. The old code ignores the extra field.

Code: `database/conversations_v3_page.py`. Tests: `tests/unit/test_conversations_v3_page_size.py`.
