# pushdsettings: a listen session's switches

Implements `cmd/pushd`'s `settingsSource` against the Redis and Firestore that Python's
pusher reads in `_run_websocket_util_trigger`. It is read-only and caches nothing: Python
reads every switch once per socket, and so does this adapter. The tests need Redis
(`scripts/with-redis.sh`) and the Firestore emulator (`scripts/with-firestore.sh`).

Reads per socket, as Python:

| Switch | Python | Reads |
| --- | --- | --- |
| Developer audio-bytes webhook interval | `get_audio_bytes_webhook_seconds` | Redis `GET users:{uid}:developer:webhook_status:WebhookType.audio_bytes`, and when it is `true`, `GET users:{uid}:developer:webhook:WebhookType.audio_bytes` |
| An enabled app takes audio bytes | `is_audio_bytes_app_enabled` | Redis `SMEMBERS users:{uid}:enabled_plugins`, then one Firestore count query per 30 ids on `plugins_data` until one is non-zero (one read each) |
| Private cloud sync | `get_user_private_cloud_sync_enabled` | Firestore `users/{uid}` (one read) |

Python also reads `get_data_protection_level` when private cloud sync is on. That value is
used only by custody, which pushd does not own, so it is not read.

| Rule | Test |
| --- | --- |
| The interval is nil unless the webhook is toggled `true` and the setting is non-empty. A `<url>,<n>` setting gives Python's `int(n)`; any other shape gives 5. A `,5` setting with no URL still buffers. | `TestWebhookSecondsFollowPythonParsing` |
| Enabled app ids are counted 30 at a time against apps whose `external_integration.triggers_on` is `audio_bytes`, stopping at the first chunk with a hit. No enabled app means no query. | `TestAudioAppsCountEnabledAudioAppsThirtyAtATime` |
| Private cloud sync is on for a missing user or field, and otherwise follows Python truthiness. | `TestPrivateCloudSyncDefaultsOnAndUsesPythonTruthiness` |
| Any failed read fails the session (Python raises, the socket closes 1011) with a `ReadError` naming the store and carrying no key or uid. | `TestEveryFailedReadFailsTheSessionWithATypedError` |
| `int()` parsing accepts whitespace, a sign and single underscores between digits. | `TestPythonIntAcceptsWhatIntAccepts` |

Known differences, at the edges: Python's `int()` also accepts non-ASCII decimal digits
(`"٣"`), which this adapter treats as unparsable (interval 5). Python iterates the enabled-app
set in hash order; this adapter sorts it, which changes neither the answer nor the worst-case
number of queries.
