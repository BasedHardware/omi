# Round 11 phone-call expectations

The Captain owns the `expect_go` field of each listed case and the corresponding
manifest rehash. The field belongs in the case JSON. Preserve every Python `then`.
Apply the following changes to copies of those outcomes. IDs below omit the
`phone-calls-` prefix. Firestore read budgets are after the existing D1
transaction-fence allowance.

## Response and effect departures

| Case | Rule | Go expectation |
| --- | --- | --- |
| `d1-twiml-while-deleting` | D1 | JSON 403, `{"detail":{"code":"account_deletion_in_progress","retryable":false,"status":"wiping"}}`, no provider effect or Firestore change. |
| `d5-list-unreadable`, `d5-twiml-unreadable` | D5 | JSON 500, `{"detail":"Internal Server Error"}`, no provider effect or Firestore change. |
| `p2-verify-other-claim-live` | P2 | JSON 409 with the same body as `verify-twilio-validation-in-progress`. No provider effect or Firestore change. |
| `p3-twiml-repeated-callsid` | P3 | 200 XML with the same dial instructions and single caller-ID lookup as `twiml-free-dial-is-counted`. The seeded slot already covers the call. Allow 4 reads. |
| `twiml-multipart-refused` | P7 | JSON 403, `{"detail":"Invalid Twilio signature"}`, no provider effect or Firestore change. |
| `d7-verify-retry-same-key` | D7, P6 | JSON 200, `{"phone_number":"+15550100001","status":"pending","validation_code":"654321","verification_sid":"CAtest00000000000000000000000002"}`. The seeded receipt supplies the answer. No provider effect or Firestore change. Allow 0 writes and 0 deletes. |
| `d7-verify-retry-no-result` | D7, P6 | JSON 409 with the same body as `verify-twilio-validation-in-progress`. The seeded intent remains in place. No provider effect or Firestore change. Allow 0 writes and 0 deletes. |

## Firestore writes

- `check-claim-at-the-limit`, `check-claim-without-zone`,
  `check-second-number-is-not-primary`, `check-verified-standard` and
  `p4-check-enhanced-friendly-name` keep the recorded response, number hash,
  record fields and claim deletion, with two changes. Keep a single
  `twilio.caller-id.read` effect (P5) and expect Firestore null for
  `friendly_name` (P4). All five recordings write enhanced rows, including
  `check-verified-standard`, which leaves the profile's level unset.
  Compare the authenticated plaintext of the freshly sealed number.
- `verify-basic`, `verify-free-with-quota`, `verify-other-claim-expired`,
  `verify-own-claim-expired` and `verify-padded-number` keep the response and
  effects. Keep the Python row's `uid`, `phone_number_hash` and `created_at`.
  Add `claimant` equal to the authenticated owner, the 32-hex `operation` and
  the owner's sealed `result` containing the exact returned
  `verification_sid` and `validation_code`. Allow 2 writes and 0 deletes.
- `verify-twilio-fails` keeps Python's 500 and single validation effect. The
  ambiguous provider result leaves one pending row with `claimant`,
  `phone_number_hash` (also the document ID), `created_at` (the case
  clock) and `operation`, with `uid` and `result` absent. Allow 1 write and
  0 deletes.
- `verify-twilio-holds-the-number` and `verify-twilio-validation-in-progress`
  keep Python's response, effects and empty Firestore diff. Allow 1 write
  and 1 delete for the intent and its withdrawal.

For the six first-attempt cases that retain a new intent, the existing
`generated-id` rule can cover the request-derived `operation` using a
32-hex reference. The retry inputs use the fixed operation derived by apix
from the fixture's explicit `Idempotency-Key`.

## D1 admission cost

Python does not apply the deletion gate to TwiML. Go performs one measured
shell marker read after signed admission, in addition to the transaction
marker reads that D1 already credits. Use these explicit read ceilings:

| Cases | Reads |
| --- | ---: |
| `twiml-no-destination` | 1 |
| `twiml-destination-not-e164` | 2 |
| `twiml-no-caller-id` | 3 |
| `twiml-caller-id-gone-at-twilio`, `twiml-destination-with-punctuation`, `twiml-free-destination-not-allowed`, `twiml-free-limit-reached`, `twiml-free-plan-off`, `twiml-identity-without-prefix`, `twiml-paid-dial`, `twiml-primary-among-two`, `twiml-protected-owner` | 4 |

## Sealed field comparison

The recorder and the Go adapter use fresh AES-GCM nonces. Add an explicit
normalizer for the two changed-document fields below. Authenticate and open
each side with the fixture key and the exact owner, then compare a digest
of the plaintext. Fail comparison on an invalid envelope, a wrong owner
or a different plaintext. Keep all surrounding document fields and cost
checks in the comparison.

| REST string field | Owner to authenticate |
| --- | --- |
| `users/{uid}/phone_numbers/{id}/fields/phone_number/stringValue`, where the row is enhanced | `uid` from the document path |
| `pending_verifications/{hash}/fields/result/stringValue` | The fixture's authenticated claimant. Compare `claimant` separately. |

Both successful token input cases stay parked under
[token-recording](token-recording.md).
