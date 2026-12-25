# Free accounts see their last 30 days (`free-history-30d`)

**Status: built, not enabled.** The Omi flag store has no such rule, so every note is shown and nobody is told
anything. Nik decided on 2026-12-25 to do it (all free accounts, 90%). The notices still wait for his approval of the
account count and the texts, and hiding waits for the omi.me wording and seven days of notice.

When the rule admits an account, its plan is free and a note was created more than `days` ago, every
user-facing read answers with a copy of the note that is locked and empty. **The stored note is never
changed, locked or deleted.** The decision is `utils/conversations/history_gate.py`; Go's detail read makes the
same one in `backend-go/internal/adapters/conversationviews/readmodel/historygate`. Both run
`backend/tests/fixtures/history_gate_cases.json`: change the rule in both.

All of this must be true before one note is hidden: the rule is at stage `hide` and admits the account, the account is
free, it was told at least 7 days ago, the date it was shown has come, and the reader is on an app that can word it.

## Who and what

- Payload, every part required; anything else tells nobody and hides nothing:
  `{"days": 30, "audience": "all_free", "stage": "notice", "starts_on": "2027-01-18", "min_version": {"ios": "1.0.700", "android": "1.0.700"}}`.
- `audience` is `all_free` or `lapsed_pro` (free now, with a paid or trial subscription before).
- `stage` is `notice` (only tells accounts) or `hide` (also hides, for the accounts already told).
- `starts_on` is the one date in the app and in the email. A day begins at 12:00 UTC here, when it has begun in every
  time zone. Moving it later makes everybody wait. Do not move it earlier once a notice was shown.
- `min_version` names the first **store** build of each app that words a hidden note. That build must also contain the
  "export your notes" wording (the PR after #30334): the older text promises an export of everything, and the export
  file has text and no sound. `1.0.700+1234` also compares the build. Use it: a version number can be reused for
  several builds. A Shorebird patch does not change the version, so a patch cannot be named here. Leave out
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
While an account has not been told, each launch of a new enough app reads the user document once for the notice, and for
a free account runs one query for an old note.

## The notice

`GET /v1/announcements/pending` carries it from stage `notice` on. An account gets it when the same rule reaches it as
for hiding (free, in the 90%, not a reviewer, new enough iOS or Android app) **and** one of its notes will be older than
`days` on the date it names. The control tenth, paid accounts, older apps and accounts without such a note get nothing.

1. The date is `starts_on`. An account told less than 7 days before it reads a later date: 8 days from that moment.
2. The app shows the notice in the reader's language with one button, OK. OK stores `free_history_notice_at` and
   `free_history_starts_at` (the date it read) on the user document, once. Closing the app without OK does not count: the
   notice comes back on the next launch.
3. No note is hidden before that date, nor before `starts_on`, nor within 7 days of OK. No stored date, no hiding.

A new account hears nothing at first. It is told once its first note is about 22 days old, or later, and always at
least 7 days before that note is hidden.

The email is a second channel, for people who do not open the app. **Nothing here sends it.** `select` cuts a list
of accounts by the same rule (control tenth, paid, no old note and already told are left out) and selects nobody
when `starts_on` is less than 7 days away. Support sends it from `help@omi.me` after the text is approved. Then record
the accounts it was *delivered* to, with the date the email named:

```bash
python scripts/free_history_notice.py select < accounts.txt > recipients.txt
python scripts/free_history_notice.py record --sent-at 2027-01-10T15:00:00Z --starts-on 2027-01-18 --apply < delivered.txt
```

In-app text (app strings `freeHistoryNoticeTitle` and `freeHistoryNoticeBody`, 49 languages; `utils/free_history_notice.py`
keeps the English):

> **Older notes will need Pro**
> Starting January 18, the free plan shows notes from the last 30 days. Older notes are hidden, not deleted. Pro
> shows all of them again. You can export your notes at any time in Settings, under Data & Privacy.
>
> [OK]

Email text (draft, not approved; `{date}` is `starts_on`):

> Subject: Your older Omi notes from {date}
>
> Hi,
>
> From {date}, the free plan shows your notes (conversations) from the last 30 days.
>
> Older notes will be hidden. This change doesn't delete anything. If you get Pro, all of them come back right
> away.
>
> You can also export your notes for free. In the app, open Settings, then Data & Privacy, then Export All Data. The
> file has the text, not the sound. Links you already shared keep working.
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

1. For stage `notice`: Nik has seen the exact count, the final texts and a test copy.
2. The store release with the hidden-note wording is out on each platform that `min_version` names.
3. For stage `hide`: the omi.me wording is live and the first notices are 7 days old. Support knows the tag and the
   answer to "where are my notes".
4. Pass the marketplace reviewer accounts with `--deny`: Go apid does not know that list.
5. Keep the MCP and developer cards on Python. Go serves only the detail read of this rule.
6. For stage `hide`: read one old note through the Go detail read the way production routes it (gateway to apid) with a
   QA account: explanation while free, full note again on Pro. The restore test covers Python only; Go has the shared
   fixtures.
7. For stage `hide`: open the web app with a QA account that has a hidden note. Write down what the screen shows, and
   that the note is back after Pro (the web app keeps its list for up to 5 minutes and a note for 60 seconds).

## Commands

From `backend/`. Add `--dry-run` to see the write first. Put the real store versions into `min_version`.

```bash
# 1. Notices only. Nothing is hidden at this stage.
python scripts/omi_flags.py --project based-hardware --database omi-flags set free-history-30d \
  --active --rollout 90 --boolean \
  --payload '{"days":30,"audience":"all_free","stage":"notice","starts_on":"YYYY-MM-DD","min_version":{"ios":"X.Y.Z","android":"X.Y.Z"}}' \
  --deny REVIEWER_UID --reason "Notices approved by Nik on DATE"

# 2. Hiding, at least 7 days later: the same payload with "stage":"hide"
python scripts/omi_flags.py --project based-hardware --database omi-flags set free-history-30d \
  --payload '{"days":30,"audience":"all_free","stage":"hide","starts_on":"YYYY-MM-DD","min_version":{"ios":"X.Y.Z","android":"X.Y.Z"}}' \
  --reason "Hiding starts"

# Off: everything is shown again within about a minute, and no more notices
python scripts/omi_flags.py --project based-hardware --database omi-flags set free-history-30d \
  --inactive --reason "rollback"
```
