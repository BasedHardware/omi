# Hebrew batch audio starts on Soniox

Modulate gets a language only when the owner turned Automatic Translation off (#28989). Without one it guesses
per utterance, and short or faint Hebrew came back in other languages. Soniox always gets the language, as a
soft hint, so it keeps English words in mixed speech.

| Audio | Decided by | Before | Now |
|---|---|---|---|
| Uploads, Python and Go | `select_intake_route` reads the served route table; the Go service gets the answer in the upload's metadata | Modulate, then Soniox | Soniox, then Modulate |
| Native recordings (server-batch pendant and phone mic, partial pages) | `record_provider.admit_record_units` | Modulate, whatever the table said | the served table's `he` row |

The Go service never chooses between the two vendors for a new unit. Native recordings in an unsupported
language stay on Python (`go_native_record.ineligible`).

`TABLE_ROUTED_LANGUAGES` holds Hebrew only. The other languages Parakeet cannot serve keep starting native
recordings on Modulate, including `zh`, `ko`, `yue`, `vi` and `th`, whose rows start uploads on Soniox.

If Soniox is unhealthy at admission the unit starts on Modulate. If Soniox fails later, the provider stage
moves the unit to Modulate as before. Units admitted before the deploy keep the vendor they were given.

**Goes live with** a backend deploy of `backend-sync`, `backend-sync-backfill` and `backend-integration`: the
table is an environment value on all three, and native recordings are admitted on `backend-integration`.

**Rollback:** remove the `he` row from `vendor_route_table.prod.json` and the overlay value, and deploy. Both
paths then start on Modulate again. `BATCH_VENDOR_LANGUAGE_SPLIT_ENABLED=false` does not undo it: that table
starts every such language on Soniox.
