# Review oracle

Use the pinned `origin/main` Python routers in DESIGN.md. The two draft cases cover generation-filtered project refs and the previous-day fallback for open-loop cards. Fixture data is synthetic. The cases require Captain registration and Python recording before they can report a parity score.

Add oracle cases for the 500-document project boundary, malformed workflow controls, encrypted cards, completed empty day, profile time zone and recap cohort. Compare the Firestore state before and after so these operations cannot gain incidental writes.

Known draft differences to close before routing traffic: apix runs auth and rate admission before handler feature gating, and its 422 issue API omits Pydantic's `ctx` field. Stored card values are projected as strings from the supported wire schema and the decoder caps decompressed payloads at 8 MiB.
