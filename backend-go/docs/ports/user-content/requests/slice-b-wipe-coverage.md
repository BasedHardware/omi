# Slice B request: account-wipe coverage for state B1 and B2 write

To: Captain and `gp-28-account-lifecycle`. Gates B2. This extends gp-28 G3.1 ("any top-level store Go writes per tenant must be erased by uid … or be self-erasing") from Firestore to Redis and GCS.

Per-tenant state written by Slice B routes:

| Key or object | Writer | Lifetime |
| --- | --- | --- |
| Redis `users:{uid}:developer:webhook:{type}` | B2 set | no TTL |
| Redis `users:{uid}:developer:webhook_status:{type}` | B2 set, enable, disable, status first-time init; auto-disable | no TTL |
| Redis `dev_webhook_health:{uid}:{type}` | B2 set and enable (reset); delivery | 7 days |
| Redis `dev_webhook_dlq:{uid}` (holds delivered payloads) | delivery | 7 days |
| GCS `{uid}/people_profiles/{person_id}/…` | B1b deletes only | wipe step 10, owner prefixes |

`{type}` ranges over all six `WebhookType` values.

Ask: confirm, with a test reference, that the Python wipe erases each no-TTL row above by uid, and say whether the 7-day rows must be purged at wipe time rather than left to expire. This design makes no statement about current coverage; its status is tracked privately in SCA-8351. B2 does not serve until this is answered.
