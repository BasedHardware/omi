# `'e2ee'` audio is encrypted at rest

Private-cloud audio for `data_protection_level: 'e2ee'` accounts (chunks, batches, framed projections, gap fills,
archived originals and custody receipts) was stored unencrypted; only `'enhanced'` encrypted it. Both levels now
write `.enc` objects through `encryption.uses_at_rest_encryption`. Server-processing gates that exclude `'e2ee'`
are unchanged.

Objects written earlier keep their plain names and are not rewritten. Readers choose decryption by extension or
object metadata, and the archived-original lookup tries `.bin.enc`, then `.bin`, for `'e2ee'` owners.
