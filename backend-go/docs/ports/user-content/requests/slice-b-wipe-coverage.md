# Slice B request: account-wipe coverage for state B1 and B2 write

To: Captain and `gp-28-account-lifecycle`. Gates B2. This extends gp-28 G3.1 ("any top-level store Go writes per tenant must be erased by uid … or be self-erasing") from Firestore to Redis and GCS.

Per-tenant keys and objects that Slice B routes touch:

| Key or object | Writer | Lifetime |
| --- | --- | --- |
| Redis `users:{uid}:developer:webhook:WebhookType.{name}` | B2 set | no TTL |
| Redis `users:{uid}:developer:webhook_status:WebhookType.{name}` | B2 set, enable, disable, status first-time init; auto-disable | no TTL |
| Redis `dev_webhook_health:{uid}:{value}` | B2 set and enable (reset); delivery | 7 days |
| Redis `dev_webhook_dlq:{uid}` | delivery | 7 days |
| GCS `{uid}/people_profiles/{person_id}/…` | B1b deletes only | wipe step 10, owner prefixes |

`{name}` and `{value}` range over all six `WebhookType` members; for every member the name equals the value. The suffix bytes differ by key family (DESIGN-SLICE-B §1): the toggle and URL keys carry the f-string form `WebhookType.{name}`, the health key carries `.value`. Recorded Python parity fixtures pin the exact bytes of every row before B2 serves.

Ask: for each row, name the mechanism that removes it after an account wipe (a wipe step by uid with a test reference, or its TTL). B2 does not serve until this is answered.
