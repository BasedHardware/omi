# Maintenance notice

A scheduled-maintenance notice that released apps already know how to show, switched by one
Omi flag store rule, `maintenance_notice`. Code: `backend/utils/maintenance_notice.py` (mobile) and
Go `apid` (`backend-go/internal/api/updates`, the macOS update-policy route).
Ships dark: no rule (the default) or an inactive rule shows nothing.

| Surface | Channel | Shown when | Dismissal |
|---|---|---|---|
| iOS, Android | `GET /v1/announcements/pending`, an `announcement` dialog on app launch | the rule admits the uid (allow lists work) | close X records `users/{uid}/dismissed_announcements/{id}` (one document read per launch while on); Not Now shows it again next launch |
| macOS | `GET /v2/desktop/update-policy?platform=macos`, a dismissible `banner` on the home shell, refreshed on activation (at most every 5 min) | the rule admits everyone (the route has no uid) | stored on the Mac by notice id |

A stored `required` desktop update policy keeps precedence over the banner. Windows and the
web app have no server-driven notice channel.

Default copy (Firestore cutover, SCA-6184):

- Title: `Scheduled maintenance Saturday Dec 5, 3–5 AM ET`
- Body: `Syncing may pause briefly; your recordings are safe on your device and will sync automatically afterward.`
- Id `maintenance-2026-12-05`; stops showing at `2026-12-06T10:00:00Z` even if the rule stays on.
- macOS button: `Help Center` → `https://help.omi.me`.

## Where the switch lives

The rule is in the flag store (`OMI_FLAGS_FIRESTORE_PROJECT` / `OMI_FLAGS_FIRESTORE_DATABASE`,
the `omi-flags` database in prod), not in the customer `(default)` database and not in the
`announcements` collection. A write freeze on `(default)`, or moving `(default)` to another
database, does not change it, and it is not part of that copy. Serving processes re-read the
store every 60 s and keep their last good snapshot when it is unreadable. An IAM fence for a
`(default)` migration must be conditioned on that database's resource name. Otherwise it also
blocks the flag store, and with it every Omi flag.

## Operate

Run from `backend/` with the flag writer identity (`prod-operator` tier for prod).
Processes pick up a change within 60 s (15 s with Redis).

Before turning it on, confirm the Cloud Run `backend` revisions that take traffic serve a commit
that contains this change. Read `status.traffic` and each revision's release SHA; the service
spec is not enough. Only the backend routes read the rule. The live preflight in `set` also
lists the pusher and batch-pipeline-worker images, because `utils/` code ships in them. Those
images do not mount these routes. When they are older than this change, the preflight answers
`RAMP_PREFLIGHT REFUSE not_live`. Then pass the audited override, which records its reason in the
flag audit log:

```bash
# See what would change, then turn it on for everyone (mobile and macOS)
python scripts/omi_flags.py --project based-hardware --database omi-flags set maintenance_notice --active --rollout 100 --reason "SCA-6184 maintenance notice on" --dry-run
python scripts/omi_flags.py --project based-hardware --database omi-flags set maintenance_notice --active --rollout 100 --reason "SCA-6184 maintenance notice on" --yes \
  --accept-not-live "maintenance_notice is read only by the backend announcement and apid update-policy routes, which serve the change"

# Off
python scripts/omi_flags.py --project based-hardware --database omi-flags set maintenance_notice --inactive --reason "SCA-6184 cutover READBACK done" --yes
```

Optional mobile-only check first: `set maintenance_notice --active --rollout 0 --allow <uid>`
shows the dialog to that one account on its next launch. macOS stays off until `--rollout 100`.

When the date or copy changes, set a payload. It must carry `id`, `title`, `body` and
`show_until`, so a moved notice cannot inherit the old stop time; `cta_text` and `cta_url` (macOS
button) are optional. The `id` must be new so accounts that dismissed the old notice see the new
one:

```bash
python scripts/omi_flags.py --project based-hardware --database omi-flags set maintenance_notice --active --rollout 100 \
  --payload '{"id":"maintenance-2026-12-12","title":"Scheduled maintenance Saturday Dec 12, 3–5 AM ET","body":"Syncing may pause briefly; your recordings are safe on your device and will sync automatically afterward.","show_until":"2026-12-13T10:00:00Z"}' \
  --reason "SCA-6184 notice moved to Dec 12" --dry-run
```

A payload that is not a JSON object, lacks a required field, has an empty field, has a
`show_until` without a time zone, or has a `cta_url` that is not `https://` turns the notice off.
Each process logs `maintenance_notice invalid payload field=<field>` and counts
`omi_fallback_total{component="feature_flags",from_mode="maintenance_notice",to_mode="disabled"}`
once.

## Verify

- Payload: `GET /v2/desktop/update-policy?platform=macos` returns `"id": "maintenance-2026-12-05"`
  with `"severity": "banner"` while the rule is on at 100 %. It returns the stored policy (usually
  `"active": false`) once the rule is off.
- Mobile: a signed-in `GET /v1/announcements/pending?app_version=…&platform=ios&trigger=app_launch`
  lists the notice first.
