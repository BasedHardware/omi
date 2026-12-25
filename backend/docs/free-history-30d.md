# Free accounts see their last 30 days (`free-history-30d`)

**Status: built, not enabled.** The Omi flag store has no such rule, so every note is shown. Creating the rule
waits for Nik's yes: omi.me tells free users they can search anything they said.

When the rule admits an account, its plan is free and a note was created more than `days` ago, every
user-facing read answers with a copy of the note that is locked and empty. **The stored note is never
changed, locked or deleted.** The decision is `utils/conversations/history_gate.py`; Go's detail read makes the
same one in `backend-go/internal/adapters/conversationviews/readmodel/historygate`. Both run
`backend/tests/fixtures/history_gate_cases.json`: change the rule in both.

Four things must all be true before one note is hidden: the rule admits the account, the account is free, it was
told at least 7 days ago, and the reader is on an app that can word it.

## Who and what

- Payload, all three parts required; anything else hides nothing:
  `{"days": 30, "audience": "all_free", "min_version": {"ios": "1.0.700", "android": "1.0.700"}}`.
  `audience` is `all_free` or `lapsed_pro` (free now, with a paid or trial subscription before).
- `min_version` names the first **store** build of each app that words a hidden note. `1.0.700+1234` also
  compares the build. A Shorebird patch does not change the version, so a patch cannot be named here. Leave out
  `macos` and `windows` until those apps have the wording.
- The rollout percentage picks accounts by the store's stable hash. 90 keeps a 10% control.
- Not free: a paid plan, a trial, a prepaid or promotional grant, an active own-key setup, a marketplace
  reviewer, and a paid period that ended less than 7 days ago (a renewal can be recorded late).
- Age is `created_at`, not `started_at`. A note still recording is never hidden. A note with a stored quota
  lock keeps that lock and its wording.
- A person who was told once, paid, and became free again is not told again.
- An unreadable flag, a flag older than 180 s, an unclear plan or a failed read shows the notes and counts a
  `feature_flags` / `free_history` fallback.

## Which reader

| Reader | Rule |
|---|---|
| iOS, Android, Mac, Windows app | Its own `X-App-Platform` and `X-App-Version`. Older than `min_version`, no version, or an app that `min_version` does not name: every note is shown |
| Web app, MCP, developer API, integrations, chat outside an app request | They have no app version. They follow the owner's devices (`users/{uid}/client_devices`, which every signed-in app request refreshes): hidden once one device has run a new enough version. No device known: every note is shown |
| Anyone with a shared link | Never asked. The page, its chat and its screenshots stay open in full, also when the link is made from a note that is hidden later |

The owner who opens their own shared link on the web sees the full note too, because that page does not know who
is reading. In the app the same note stays hidden. A hidden note cannot be newly shared; sharing can be turned off.

## What a hidden note looks like

| Read | Answer |
|---|---|
| Lists, folders, Home, tasks page, chat blocks | The row with its dates, no title, text or summary; `is_locked: true`, `lock_reason: "history"`. The tasks page ends at the first hidden note |
| Detail (Python and Go), audio | 402 with `X-Omi-Lock-Reason: history` |
| App, chat, MCP, developer and integration search | Only notes newer than the cutoff are searched; chat and MCP are told that older ones are hidden |
| Developer API item, integrations list | Left out or 404, as a quota-locked note is today |

Turning sharing off, deleting (app and developer key) and `/v1/users/export` work on hidden notes.

Not hidden: tasks, memories, goals, people, daily recaps, counts, and background jobs. A job must never read
through the gate, because it could save the empty copy; `test_only_user_facing_reads_know_the_gate` holds the
list of readers.

## Coming back

The plan is read from Firestore on each request that meets an old note, so everything is back on the first
read after the plan changes. Phone and Mac show it on their next refresh, the web app within 5 minutes (its
list cache) or on reload.

## Cost

Without the rule: a dictionary lookup, no extra read. With it: one user-document read per request, only when a
page holds an old note or when searching, and for web, MCP and API reads one more query of the owner's devices.
While an account has not been told, each launch of a new enough app reads the user document once for the notice.

## The notice

Creating the rule does not hide anything on that day. It starts the notices:

1. A free account in the 90% opens a new enough iOS or Android app. `GET /v1/announcements/pending` carries the
   notice, and the app shows it as a dialog. The control tenth, paid accounts and older apps get nothing.
2. Closing the dialog stores `free_history_notice_at` on the user document, once. Seen but not closed does not
   count: it comes back on the next launch.
3. 7 days after that date the rule starts for that account. No date, no hiding.

The email is a second channel, for people who do not open the app. **Nothing here sends it.** Support sends it from
`help@omi.me` after the text is approved. Then record the accounts it was *delivered* to:

```bash
python scripts/record_free_history_notice.py --sent-at 2027-01-10T15:00:00Z --apply < delivered-uids.txt
```

In-app text (`utils/free_history_notice.py`; English only, the date is filled in):

> **Older notes will need Pro**
> Starting January 18, the free plan shows notes from the last 30 days. Older notes are hidden, not deleted. Pro
> shows all of them again. You can export everything at any time in Settings, under Data & Privacy.

Email text (draft, not approved; the date is at least 8 days after sending):

> Subject: Your older Omi notes from {date}
>
> Hi,
>
> From {date}, the free plan shows your notes from the last 30 days.
>
> Older notes will be hidden. We do not delete them. If you get Pro, all of them come back right away.
>
> You can also export everything for free. In the app, open Settings, then Data & Privacy, then Export All Data.
> Links you already shared keep working.
>
> Questions? Just reply to this email.
>
> Omi Support

## The 90 / 10 test and when to stop

One account is one unit. Its arm is `omi_flags.evaluate(rule, uid).enabled`: true for 90%, false for the control
tenth. The hash is stable, so do not change the percentage during the test. Compare only accounts in the audience that
have a new enough app and a note older than 30 days. Day 0 is the notice date for the 90%, and for control the first day
on a new enough app after the switch-on. Read it every day from the first notice; decide on day 35 (7 days of
notice and 28 days hidden).

The numbers are **proposals for Nik**, not agreed limits. With about 8,000 against 900 accounts, a difference
below about 3 points in a share near 30% cannot be told from chance.

| Signal | How to read it | Stop when |
|---|---|---|
| App removals | No removal event reaches us. Read the share of accounts without an app request in the last 7 days (`last_active_at_mobile`), and account deletions, by arm | The share is 4 points above control two days in a row, or deletions are twice control with at least 10 in the 90% |
| Store ratings | App Store Connect and Play Console. They cannot be split by arm | The average of the last 7 days is 0.3 below the 28 days before the switch-on in either store, or 5 reviews in 7 days name missing or hidden notes |
| Support tickets | Intercom tag `free-history`, set by Support on every ticket about missing, locked or hidden notes | 20 in 7 days, or 0.5% of the accounts whose notes are hidden, whichever is first |
| Refunds | Stripe refunds and disputes within 14 days of a first payment, by arm | The refund share of the 90% is twice control with at least 10 refunds, or one dispute names this rule |
| Cancellations | Trials and plans started after day 0 and cancelled within 14 days, by arm | 10 points above control with at least 30 starts in the 90% |

Any one of them stops the test: run the "off" command, then look. Also stop when `feature_flags` / `free_history`
fallbacks pass 1% of the reads the rule decides. Success is more accounts paying by day 35 in the 90% than in control.

## Before switching on

1. Nik's yes, and the omi.me wording.
2. The store release with the hidden-note wording is out on each platform that `min_version` names.
3. The two texts above are approved. Support knows the tag and the answer to "where are my notes".
4. Pass the marketplace reviewer accounts with `--deny`: Go apid does not know that list.
5. Keep the MCP and developer cards on Python. Go serves only the detail read of this rule.

## Commands

From `backend/`. Add `--dry-run` to see the write first. Put the real store versions into `min_version`.

```bash
# On: starts the notices; the first notes are hidden 7 days after the first closed notice
python scripts/omi_flags.py --project based-hardware --database omi-flags set free-history-30d \
  --active --rollout 90 --boolean \
  --payload '{"days":30,"audience":"all_free","min_version":{"ios":"X.Y.Z","android":"X.Y.Z"}}' \
  --deny REVIEWER_UID --reason "Nik: yes on DATE"

# Off: everything is shown again within about a minute, and no more notices
python scripts/omi_flags.py --project based-hardware --database omi-flags set free-history-30d \
  --inactive --reason "rollback"
```
