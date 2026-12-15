# Speech profile storage

- `TestRetractBase` and `TestNewTeachingSurvives` check that retraction preserves shared samples and newer teaching data.
- `TestEmbeddingPool` checks normalization and rejection of invalid vectors.
- `TestCacheCommands` covers duration and signed URL caching. The [HTTP tests](../../api/transcribehttp/README.md) exercise uploads and deletion against the emulators.
