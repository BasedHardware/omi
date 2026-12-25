# Erasing a deleted account from PostHog

After an account wipe has completed, backend-sync asks PostHog to delete the person with the events and
session recordings. The wipe never waits for PostHog. Code:
`services/users/account_analytics_erasure.py` and `database/account_deletion_analytics.py`.

## Who it runs for

The Omi flag store rule `account_analytics_erase` decides, read for each account right before its request. No
rule or an inactive rule means nobody. While the flag store cannot be read nothing is sent either: unlike other
flags, this one does not keep its last answer.

```
python scripts/omi_flags.py --project <project> set account_analytics_erase --active --rollout 0 --allow <uid> --reason "..."
```

- Order: a new QA account, then a few finished deletions, then 100%. Each step needs its own approval.
- An account that must not be erased goes on the rule's deny list, which wins over the allow list and the
  percentage.
- Never pass `--mirror-posthog`: the lists hold account ids.
- To stop, set the rule `--inactive`. Later requests stop within 15 seconds, or a minute without Redis. What
  PostHog has accepted cannot be taken back.
- After 100%, remove the rule and its check. From then on a legal hold is what keeps an account.

Only a deletion that first completes after this shipped is ever picked up. Older ones are left alone, also
when the allow list names them, the rule is at 100%, or the T+7 check or a late VM makes their wipe run again.

## How it runs

1. The write that completes a wipe sets `analytics_erase_due_at` on `account_deletions/{uid}` to one day later.
   A legal hold can still be placed in that day.
2. Every five minutes one backend-sync instance handles the due accounts, at most 25 per pass.
3. Right before each request it checks that the rule admits the account, that the marker still says
   `completed`, that nobody can sign in with the id, that PostHog keeps no other live account on the same
   person, and that no legal hold is active. The hold gate stays closed until PostHog answers, for 20 seconds
   at most. PostHog then deletes on its own: a hold placed after that comes too late.
4. The request repeats every 7 days for 90 days, and after that until one finds nobody. An empty answer right
   after a failed request does not count.

| Case | What happens |
| --- | --- |
| The rule does not admit the account, or the flag store cannot be read | Send nothing, look again after 6 hours |
| PostHog fails or answers with an error | Retry after 5 minutes, doubling to 6 hours, without a limit |
| Active legal hold | Look again after one day |
| Somebody can sign in with the id | Send nothing, look again after 7 days |
| PostHog keeps another live account on the same person | Send nothing, raise the alert, look again after 7 days |
| The marker is no longer `completed` | Stop. The next completion of the wipe starts it again |

When PostHog finds the person again after an accepted request, the row gets `analytics_erase_returned_at` and
the log says `outcome=returned`. Look at those rows by hand.

## Two accounts on one person

PostHog deletes a whole person, with every id on it. When one of those ids belongs to another account, the
job sends nothing. It asks for all ids inside the same hold gate, right before the delete. An answer that is
missing, or names a person without the id it asked about, counts as a failure and nothing is sent. An empty
list means that PostHog does not know the id, and the request still goes out. Device ids (a UUID, or
`$device:` with a UUID) do not count. Another account may go too when this job erases that one as well: the
rule admits it, its wipe completed after this shipped, it cannot sign in and it has no active hold.

The row gets `analytics_erase_linked_at`, the last time this was seen, and the alert fires every week until
it is settled. If the owner is deleting both accounts, it settles itself once the second wipe is complete.
Otherwise split the deleted id off the person in PostHog, together with the device ids that were only used
with it, and check there that their events moved too. Each split id becomes its own person: the next look
erases the one with the account id, and the persons of the device ids have to be deleted by hand, with events
and recordings.

## Key

| | |
| --- | --- |
| Name in PostHog | `omi-account-deletion` |
| Rights | `person:write` only, one project only |
| Place | Secret Manager `POSTHOG_PERSON_ERASE_API_KEY`, pinned to a version |
| Reader | backend-sync, the only service with this variable |

- Never use a wider personal key here.
- To replace the key: add a version, change the pinned version in `deploy/runtime_env/prod.overlay.yaml`,
  deploy, then delete the old key in PostHog.
- Without the variable the job does not run, and due accounts wait.

## Watch

- `omi_scan_loop_rows_total{loop="account_analytics_erase"}`: `error` is a failed request, `stayed` is a
  person shared with another live account, `progressed` is every other account handled, also held, stopped and
  not yet admitted ones.
- `event=account_analytics_erase outcome=accepted|returned|failed|held|sign_in_exists|linked_account|stopped|not_open`
  is logged for each account, without its id.
- A shared person logs `event=account_deletion_recheck_failed stage=analytics_linked_account`, which the
  existing alert reads.
- Five failures in a row for one account, about an hour and a half, log
  `event=account_deletion_recheck_failed stage=analytics`, which the same alert reads. The rows are those in
  `account_deletions` with `analytics_erase_failures >= 5`.

After the first step, delete the QA account with events that the rule names. A day later its row must show
`analytics_erase_requests: 1`, and PostHog must no longer find the person after a few minutes.
