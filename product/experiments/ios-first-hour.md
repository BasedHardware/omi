# iPhone first hour, internal verification

Only development builds on a physical iPhone may participate. The endpoint requires the development
Firestore project and a test account explicitly listed in OMI_FIRST_HOUR_QA_UIDS. No production rule,
public enrollment or billing change is part of this verification.

During baseline, both groups see ordinary Home. Setting OMI_FIRST_HOUR_QA_TRIAL_ENABLED to 1
allows the invitation for newly assigned test accounts in the treatment group. Existing assignments
keep their original mode. Clear the UID list to close access.

The server records the first eligible Home visit within 24 hours of first pairing, after onboarding
and any blocking prompts, while the account's pendant is connected. It assigns once per account,
independently of the onboarding paywall. Keep the paywall variant or the absence of a paywall for
stratified checks. The invitation group includes people who decline or never start.

Count a return when a distinct speech session from the same pendant starts 24 to 48 hours after
assignment, inclusive at 24 and exclusive at 48. Use original device times. Exclude phone recordings,
continuations and duplicate uploads. Verify both arms against real recordings before interpreting results.
Check capture continuity, reconnection, access to sources and lock screen privacy.

Before considering recruitment, specify the late upload window and sample size for the planned split.
Compare account return proportions once, after all windows close. Require the entire 95% confidence
interval for the difference to be positive and capture to remain healthy. Keep ordinary Home otherwise.
