# User settings storage

- Language and transcription mode are written together while preserving unrelated settings (`TestLanguageAndProfileReadThroughShell`).
- Deletion wins over a settings write (`TestDeletingOwnerCannotWrite`).
- Location revocation is durable even if Redis cleanup is lost (`TestRevocationRemainsAuthoritativeWhenRedisCleanupIsLost`).
