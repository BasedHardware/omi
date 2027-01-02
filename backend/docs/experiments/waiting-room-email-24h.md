# Waiting Room email at 24 hours

David Zhang approved building this experiment on 2026-12-30 (Waiting Room decision, Fork 3).
**Keep the backend Omi rule `waiting-room-email-24h` absent or inactive until David approves the copy.**
The day-three email experiment stays retired. This change grants no secret access.

## Enrollment and measurement

The authenticated `POST /v1/users/waiting-room` records the first server-observed entry. Only entrants with
the flag enabled at entry and delivery qualify. An order or ownership signal is permanent, even if
it arrives before entry. A phone retries pending owner signals when the gate reopens or resumes.
An offline event that never reaches the server cannot be checked.

The existing quarter-hour notifications job checks up to 100 due accounts per pass, starting 24 hours
after entry and expiring at 25 hours. It consumes each opportunity transactionally, preferring a missed
email over a duplicate. Require entry within 24 hours of Firebase account creation, a verified email,
no onboarding completion or pairing evidence, no deletion request or lifecycle opt-out, explicit
unsuppressed Klaviyo email subscription and a successful empty all-history Shopify order search.
Unknown eligibility means no mail.

Use the existing experiment ledger with the immutable ID `waiting_room_email_24h`.
Enroll both arms at eligibility, before delivery. The salted UID draw assigns 80% to treatment
and 20% to control independently of flag rollout. Compare the fraction of enrolled accounts with a
Shopify hardware order in the following seven days across arms, including failed deliveries.
Use the same account email match in both arms. The store link measures attributed clicks and
orders only. Stop for any duplicate, known owner, opt-out violation or broken unsubscribe.

## Before activation

Release must separately provision the notifications job with the existing lifecycle bindings
(`RESEND_API_KEY`, `LIFECYCLE_EMAIL_SIGNING_SECRET` shared with the API, and HTTPS `BASE_API_URL`),
a read-only `KLAVIYO_PRIVATE_API_KEY` for profiles and a `SHOPIFY_ADMIN_ACCESS_TOKEN` for
omidotme with order and all-order read scopes. Verify unsubscribe and suppression with internal
accounts first. Use a backend-only boolean rule with no variant. Deactivate it to stop enrollment
and delivery. No scheduled backlog is created while the flag is off.
