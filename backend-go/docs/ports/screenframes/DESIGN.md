# Screen frames package slice

Foundation `3e2cf08ed2`. Integration `4eea163ae9`. Python review against `a4d6bca7aa`.

| Surface | Python entry point | State and boundary |
| --- | --- | --- |
| Screen activity sync | `backend/routers/desktop_screen_crisp.py:115–254` | At most 100 inputs. Replace device-qualified rows in one deletion-fenced transaction, last occurrence wins. Preserve locally attested capture eligibility. Deliver metadata for one matching device and generation. |
| Screen activity list and summary | `backend/routers/focus_sessions.py:128–171`, `backend/database/screen_activity.py:112–144,200–301` | Ascending UTC timestamps, inclusive day bounds, exact app equality. Summary uses 5,000 rows and one lookahead. Coverage describes observed rows. |
| Frame request create, status, pending and state | `backend/routers/frame_requests.py:203–319`, `backend/database/frame_requests.py:453–805` | Preserve the Python collection, wire defaults, dedupe hash, quota and owner/device/generation checks. Transactions precede object effects. |
| Frame request upload, promote and photo image | `backend/routers/frame_requests.py:66–137,322–565`, `backend/database/frame_requests.py:254–442,805–879` | Parse and re-encode bounded images before the object write. Reserve cleanup receipts before copying. Attach the row, photo and conversation flags atomically. Serve image bytes after ownership and photo checks. |
| Screenshot settings, reads, deletes and sharing | `backend/routers/screen_frames.py:166–190,342–441`, `backend/utils/screen_frames/enforcement.py:86–210,247–263` | Account and conversation settings gate reads. Only this environment's stored frames are signed. Deletion and revision updates share an owner-fenced transaction. |
| GET screenshots and PATCH screenshot-sharing | `backend/routers/screen_frames.py:363,416` | Free history applies on GET and when enabling sharing. Both DELETE routes and PATCH check ownership and deletion in the write transaction. |
| GET shared/screenshots | `backend/routers/screen_frames.py:459` | Public projection excludes neighbouring claims. Before traffic, decide whether to retain Go’s additional exclusion of locked rows and its refusal of untrusted captures when the account date is unavailable. Python can consult Firebase Auth for the date. |
| Adjudication | `backend/routers/screen_frames.py:193–339` | Retain Python routing for the privacy judge, approval, derived artifacts, replay and notes refresh. |

Metadata lives under `users/{uid}`. Account generation is read inside request transactions. A missing control document has generation zero. A malformed control document refuses frame-request authority. Every protected Firestore read and write checks the account deletion marker through docstore. External object operations check the live request capability. The service issues URLs only after the storage bucket and audience gates pass.

Upload failures can leave an object with ambiguous commit status. An owner-scoped receipt records the object before writing it, and the reference and receipt commit together. Promotion reserves a deterministic destination receipt and leaves a temporary cleanup receipt until delete succeeds. Screenshot deletion records cleanup debt before attempting object deletion. Retries can observe committed metadata and resume from its recorded state. Background frame retention and cleanup sweeps stay in Python. Adjudication and other LLM/vision work stay in Python.

This slice has no production mount. Object storage, signing, vector entitlement and keyframe reconciliation require production adapters before rollout.

## D4 routing

Five owner GETs are [pure reads with activity hooks](../apix/readonly-unlock-inventory.md).
Pending requests can prune stale rows and owner screenshots can schedule cleanup.

The public screenshot GET requires explicit cache approval because Python
refreshes the Redis owner hint. Go asks the conversations collection group
for at most two matching IDs to reject ambiguous owners. It validates the
document path and checks all sharing fields, account settings and frames
inside the discovered owner's `ReadTenant` snapshot.

Pending GET prunes expired requests. Treat it as a write alongside sync, create, state, upload, promote, both settings and sharing patches, and both deletes. Adjudication remains on Python.

Go accepts PNG and JPEG uploads and returns HTTP 415 for WebP. Keep uploads on Python for WebP, EXIF orientation and Pillow resampling. Go only accepts lifecycle metadata on the state endpoint and reserves upload and attachment for dedicated routes. The deletion receipts below add storage operations compared with Python.

## Implicit state

Python upload keeps the object reservation in request memory until its metadata transaction succeeds or reconciliation writes an orphan receipt. The Go upload reserves durable cleanup before object creation. Python promotion reserves the destination and displaced-source receipts around copy and attach. The Go draft commits the displaced-source receipt with the permanent reference. Frame age alone cannot determine if a referenced object is safe to remove.

## Crash and race table

| Boundary | Durable state |
| --- | --- |
| Before upload object creation | Owner generation and claim checked. Cleanup receipt identifies the only object this attempt may create. |
| After upload object creation, before acknowledgment | The cleanup receipt survives an uncommitted transaction. A committed transaction instead records the exact object in the uploaded row and removes the receipt. |
| After promotion copy | The deterministic permanent destination has a cleanup receipt until the atomic attach. |
| Concurrent attach or lost response | The attached row and photo reference identify the winner. Readers check generation, device and conversation before reusing it. |
| After attachment, before source cleanup | The permanent reference and displaced-source cleanup receipt are committed together. |
| After screenshot metadata deletion | The revision, deleted metadata and bucket-specific object cleanup receipts commit together. The adapter acknowledges a receipt after deleting the local objects. |
| Account deletion interleaves with a transaction | docstore refuses writes in the deletion fence. Any effects already started remain covered by the recorded receipt and the object-store deletion contract. |
