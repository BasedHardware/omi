# Paused pendant: one reminder and a Resume button

A pause has no end. The pendant's light looks normal, Home says "Paused" with no way to resume, and
every other reminder needs a disconnected pendant. This test asks whether one notification and a
Resume button bring the recording back.

Not started. The server rule stays absent until the screens are approved.

| Arm | What the owner gets |
|---|---|
| `control` | today's app |
| `test` | one phone notification, "Omi is still paused", whose tap opens Home, and Resume on Home's paused row |

Nothing resumes by itself in either arm.

## Assignment and audience

- Key `paused-pendant-reminder`, 50/50, drawn once per account by the server
  ([how](README.md#start-a-server-assigned-experiment)). The app acts on the last answer it kept, so
  the arm is known in the background and offline.
- Server audience: proven pendant owners on a paying plan. Widening it is a rule change, read
  separately.
- The app enrols a pause, the same way in both arms, when all of these hold: the consumer pendant is
  connected and paused by a person (not by the long-silence rule); the phone is not recording and no
  call is active; double tap is not set to pause; the pause is 12 hours old; the account has an arm;
  and it is before 2027-01-31 00:00 UTC, the end date in the app.
- The server's own exposure (`$feature_flag_called`) covers everyone in the audience who opens the
  app. The analysis counts only accounts with an enrolled pause.

## When a pause began

The pendant keeps its pause but no time for it, and only an app can set it. The phone stores the start
of every pause it makes, so a pause made on this phone has its true start even if the app was closed
since. One made elsewhere, or found after a reinstall or sign-out, counts from the moment this phone
first sees it. A phone recording that borrows the pause restarts it. Each of these can only make the
reminder later than 12 hours, never earlier.

## When the notification can fire

While the pendant is linked, the app checks when it reconnects, when the app returns to the foreground, and every 30
minutes while its code runs. Not between 22:00 and 08:00 on the phone's clock: a later check sends it.
If notifications are off for Omi nothing is posted, and the reminder is kept for a later check. It is
an ordinary notification, so Focus and Do Not Disturb apply. A reminder ends with its session.

| | Can fire | Cannot fire until the app is opened |
|---|---|---|
| iPhone | app open; app in the background, when iOS wakes it for the pendant's Bluetooth traffic | force-quit; ended by iOS and relaunched only for Bluetooth; phone restarted |
| Android | app open; app in the background with its activity alive | swiped away or activity destroyed; force-stopped; phone restarted |

In deep sleep a check can run late on both. Never more than one per pause on a phone. An owner who uses
one pendant with two phones can get one on each.

## Measures

Events, all from the app: `Paused Omi Reminder Enrolled` (both arms), `Notified` and `Tapped` (`test`),
`Resumed` and `Recorded` (both arms; the first pendant audio after the pause ended).

- **Primary:** share of enrolled accounts with no `Recorded` within 3 days of their first enrolment.
  The target for `test` is set with the approval of the test and is not repeated here.
- **Secondary:** resumed within 3 days; tapped of notified.
- **Guard:** owners who turn notifications off (`notifications_allowed` on a later enrolment).
- About 220 accounts per arm detect a fall of ten points at 80% power. If two weeks bring fewer,
  report the interval, not a verdict.

`Recorded` is live pendant audio reaching this phone. Audio kept on the pendant and synced later, or
heard by another phone, is not counted, equally in both arms.

## Before the start

1. The screens are approved.
2. The five events are kept at 100% (`contracts/analytics/posthog.json`). At the default 2% sample the
   readout is meaningless. This needs a signed waiver.
3. A build or patch that carries the reader is out.

From `backend/`:

```bash
python scripts/omi_flags.py --project based-hardware --database omi-flags experiment-preview paused-pendant-reminder \
  --audience owners --plans paying --data-project based-hardware --data-database omi-uc1
python scripts/omi_flags.py --project based-hardware --database omi-flags experiment-start paused-pendant-reminder \
  --arms control=50 test=50 --audience owners --plans paying \
  --data-project based-hardware --data-database omi-uc1 \
  --accept-not-live "the app reads this key through ServerExperiments" --reason "<who approved, why>"
```

## Two-week readout

Stop enrolment after 14 days, wait 4 days, then read. `--rollout 0` keeps every assigned arm, and an
account that has its arm can still enrol a pause until the end date, so read promptly.

```bash
python scripts/omi_flags.py --project based-hardware --database omi-flags experiment-start paused-pendant-reminder \
  --rollout 0 --reason "two weeks of enrolment done"
```

Then run [the readout](../../contracts/analytics/consumers/paused-pendant-reminder.hogql):

```bash
jq -Rs '{query: {kind: "HogQLQuery", query: .}}' contracts/analytics/consumers/paused-pendant-reminder.hogql |
  curl -sS "$POSTHOG_HOST/api/projects/302298/query/" -H "Authorization: Bearer $POSTHOG_API_KEY" \
    -H 'Content-Type: application/json' -d @- | jq -r '(.columns | @tsv), (.results[] | @tsv)'
```

Check arm counts first (they should be close to equal), then `still_silent_percent`.
