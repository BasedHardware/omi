# Free accounts see their last 30 days (`free-history-30d`)

**Status: built, not enabled.** The Omi flag store has no such rule, so every note is shown. Creating the rule
waits for Nik's yes: omi.me tells free users they can search anything they said.

When the rule admits an account, its plan is free and a note was created more than `days` ago, every
user-facing read answers with a copy of the note that is locked and empty. **The stored note is never
changed, locked or deleted.** The decision is `utils/conversations/history_gate.py`; Go's detail read makes the
same one in `backend-go/internal/adapters/conversationviews/readmodel/historygate`. Both run
`backend/tests/fixtures/history_gate_cases.json`: change the rule in both.

## Who and what

- Payload: `{"days": 30, "audience": "all_free"}` or `"lapsed_pro"` (free now, with a paid or trial
  subscription before). Anything else hides nothing.
- The rollout percentage picks accounts by the store's stable hash. 90 keeps a 10% control.
- Not free: a paid plan, a trial, a prepaid or promotional grant, an active own-key setup, a marketplace
  reviewer, and a paid period that ended less than 7 days ago (a renewal can be recorded late).
- Age is `created_at`, not `started_at`. A note still recording is never hidden. A note with a stored quota
  lock keeps that lock and its wording.
- An unreadable flag, a flag older than 180 s, an unclear plan or a failed read shows the notes and counts a
  `feature_flags` / `free_history` fallback.

## What a hidden note looks like

| Read | Answer |
|---|---|
| Lists, folders, Home, tasks page, chat blocks | The row with its dates, no title, text or summary; `is_locked: true`, `lock_reason: "history"`. The tasks page ends at the first hidden note |
| Detail (Python and Go), audio | 402 with `X-Omi-Lock-Reason: history` |
| App, chat, MCP, developer and integration search | Only notes newer than the cutoff are searched; chat and MCP are told that older ones are hidden |
| Developer API item, integrations list | Left out or 404, as a quota-locked note is today |
| Shared link, its chat and its screenshots | Not available, as for a quota-locked note |

Turning sharing off, deleting (app and developer key) and `/v1/users/export` work on hidden notes.

Not hidden: tasks, memories, goals, people, daily recaps, counts, and background jobs. A job must never read
through the gate, because it could save the empty copy; `test_only_user_facing_reads_know_the_gate` holds the
list of readers.

## Coming back

The plan is read from Firestore on each request that meets an old note, so everything is back on the first
read after the plan changes. Phone and Mac show it on their next refresh, the web app within 5 minutes (its
list cache) or on reload, and shared pages on the next load.

## Cost

Without the rule: a dictionary lookup, no extra read. With it: one user-document read per request, only when a
page holds an old note or when searching.

## Before switching on

1. Nik's yes, and the omi.me wording.
2. An app release that skips the one-time free-cap offer for `lock_reason: "history"`. Apps without it treat
   every locked row as the quota lock: they offer once and say "N recordings waiting".
3. Pass the marketplace reviewer accounts with `--deny`: Go apid does not know that list.
4. Keep the MCP and developer cards on Python. Go serves only the detail read of this rule.

## Commands

From `backend/`. Add `--dry-run` to see the write first.

```bash
# On: every free account, or --payload '{"days":30,"audience":"lapsed_pro"}'
python scripts/omi_flags.py --project based-hardware --database omi-flags set free-history-30d \
  --active --rollout 90 --boolean --payload '{"days":30,"audience":"all_free"}' \
  --deny REVIEWER_UID --reason "Nik: yes on DATE"

# Off: everything is shown again within about a minute
python scripts/omi_flags.py --project based-hardware --database omi-flags set free-history-30d \
  --inactive --reason "rollback"
```
