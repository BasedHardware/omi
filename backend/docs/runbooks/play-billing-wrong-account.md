# Google Play · Restore Pro on the original Omi sign-in

Use this when a customer reports paying through Google Play and seeing Free in Omi. Keep the investigation in the private support case. Tell the customer to avoid buying again while you check.

1. Verify control of the current Omi sign-in through an authenticated support request after fresh sign-in. Use only the case's purchase reference in approved read-only billing tools. Confirm with Google Play that the purchase is for Omi Pro and currently grants access. A screenshot or matching email alone is insufficient.
2. Have an authorized billing reviewer verify that this purchase has one existing Omi owner. If the current account owns it, use ordinary Restore troubleshooting. If ownership is uncertain, the purchase is inactive, or verification is unavailable, stop and escalate privately to billing. Never infer a mismatch from Free alone.
3. Ask the customer to use their original Omi sign-in method. Never disclose the owner's email, provider, or account identifiers. Before switching, ensure recordings have synced and the customer can return to the current account. Use the normal sign-out confirmation. If they cannot access the original sign-in, route to account recovery and stop.
4. Verify control again through a fresh authenticated support request from the original sign-in referencing the same case. Have the reviewer confirm that this authenticated account owns the verified purchase. If either proof is missing or conflicts, stop. Never request passwords, codes, session credentials, or purchase tokens.
5. With the purchasing Google Play account selected and the owning Omi account signed in, open the Omi plan screen and tap **Restore**. Refresh the plan and confirm Pro access. If Free persists, escalate in the same private case without asking the customer to resubscribe.

Count one support-assisted resolution only after confirmed access. Report aggregate totals only and suppress buckets below 10. Keep case details out of analytics, public issues, and logs.

Never manually edit Firestore, reassign Play ownership, merge accounts, grant access, change billing, or decide refunds. Refer refund requests to the billing team.

## Aggregate readback

Before rollout, verify that Firestore TTL is active for the `expires_at` field on the `play_restore_totals` collection group. Each increment sets expiry 90 days ahead. The registry declaration alone does not enable deletion.

An authorized billing operator runs `python -m scripts.play_restore_report --assisted` once per confirmed assisted resolution from the backend environment. Never pass case details. Record completion only in the private case to avoid double counting.

Release the compatible Android client only after review. The backend defaults on. Set `ANDROID_PLAY_RESTORE_HINT=0` to stop new hints and counter writes. Record activation in UTC. After 14 full UTC days, run `python -m scripts.play_restore_report --first-full-day YYYY-MM-DD` with the first full day of exposure. The command sums the preceding and following 14 days separately. None means suppressed or unavailable. A missing baseline is unknown. Ratios use event counts, not unique customers. A recovery can cross the window boundary. Telemetry is best effort and never authorizes access.
