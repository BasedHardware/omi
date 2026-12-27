# A saver claim no longer walks past every settled piece

A claim of the [playback saver](../audio-custody-and-playback.md#playback-saver-claims) reads the pieces in order of the
age of their staged copy and stops at eight waiting sessions. Pieces of sessions that owe no save stay in that index, so
every claim read all of them again, and its time grew with their number.

`workerd` now remembers where the first waiting session was, for ten minutes at most and in its own memory only. The first
claim after that walks from the oldest copy, looks each session up once instead of once per piece, and finds what was
queued behind the place. The order, the limits, the leave-out list and the checks on deleted conversations are unchanged.

Measured on invented rows in PostgreSQL 16 on the shared test server, for a claim that finds no old copy waiting:

| Older pieces that owe no save | Index the claim walks | Before, every claim | First claim now | Next claims now |
| --- | --- | --- | --- | --- |
| 964,800, small rows | `session_audio_age` | 1.3 s | 0.42 to 0.50 s | 0.01 to 0.03 s |
| 964,800, small rows | `session_audio_age_wide` | 1.3 s | 0.30 to 0.33 s | 0.01 to 0.03 s |
| 2,794,800, table of 7.5 GB | `session_audio_age`, 77 MB | 5.3 to 5.4 s | 2.3 to 2.5 s | 0.02 s |
| 2,794,800, table of 7.5 GB | `session_audio_age_wide`, 449 MB | 5.4 to 5.5 s | 1.0 to 1.1 s | 0.01 to 0.03 s |

The data was in memory. Over `session_audio_age`, the index of migration 026, the first claim also reads the pieces
themselves, 5.5 GB in the largest case, and from a cold disk that takes longer; this was not measured. An installation
with many pieces can build a second index beside it from
[its own file](../../../../backend-go/internal/adapters/sessionstore/session_audio_age_wide.sql). It holds the columns the
walk needs, so 0.35 GB is read then. PostgreSQL chooses it by itself, and claims work without it. No migration changes.

No setting or metric changes. A rollback to the previous image needs nothing else.
