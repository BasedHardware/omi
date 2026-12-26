# pushdprojection

`Debt.Mark(ctx, uid, cids)` is pushd's half of Python's playback projection debt
(`backend/database/record_projection_rebuild.py` `mark_many`): after a committed custody
window it leaves one content-free marker per conversation at
`record_projection_rebuild_jobs/{sha256(json.dumps([uid, cid], separators=(',', ':')))}`,
and Python's rebuild job projects `audio_files` from the raw custody objects. It implements
`cmd/pushd`'s `projectionDebt` port, bound by `cmd/pushd/custody.go`.

Per `Mark`: one transaction attempt (`docstore.FencedLimited`, 1), so an ABORTED commit is
not retried, as Python's `mark_many` commits once with `retry=None`: one read (the owner's
deletion marker) and one commit of one `set` per distinct conversation, all with one clock
timestamp.

| Rule | Test |
| --- | --- |
| Marker ids equal Python's `marker_id`, byte for byte, for escapes, control characters, non-ASCII and astral code points (`testdata/generate.py` writes `testdata/marker_ids.json`). | `TestMarkerIDMatchesPython` |
| Every uid or cid `marker_id` refuses (empty, `/`, over 256 bytes), invalid UTF-8, and 0 or over 256 distinct cids are refused before any clock read or Firestore call. | `TestMarkRefusesOutOfBoundsBeforeIO` |
| One `set` of exactly `{kind, owner_id, conversation_id, requested_at}` per distinct cid, one timestamp; a later `Mark` replaces the marker and advances its `update_time`. | `TestMarkSetsOneMarkerPerDistinctConversation` |
| An owner being deleted gets no marker. | `TestMarkRefusesAnOwnerBeingDeleted` |
| Python's `pending_version` reads a Go marker and Go addresses a Python marker; after a rebuild observes v1 and Go marks again, `retire_observed(v1)` and `retire_stale(v1)` fail and Go's marker stays. | `TestPythonAndGoDebt` |

Run the cross-language test with the emulator and the backend's Python 3.11:
`PUSHDPROJECTION_TEST_PYTHON=$PWD/../backend/.venv/bin/python scripts/with-firestore.sh go test -race ./internal/adapters/pushdprojection`
from `backend-go/`.
