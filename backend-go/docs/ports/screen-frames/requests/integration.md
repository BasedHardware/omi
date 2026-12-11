# Captain integration

Register `mountScreenframes` in the apid generated mounts and parityd factory map. Add `screen-frames` ownership, route and rule inventory to `parity/units.json`, then record and rerecord the corpus against the pinned Python sources. Route adjudication to Python.

Supply the deployment adapters before routing traffic. Wire the data-plane and account-control stores where they differ. Supply desktop sync hooks for vector entitlement, vector writes and keyframe reconciliation (`backend/routers/desktop_screen_crisp.py:152–224`). The draft returns retryable unavailable for embedded sync after storing its raw rows when these hooks are absent. Plain sync can deliver existing requests.

The pinned docstore query API requires a projection. List returns the fields written by the pinned screen sync adapter, plus the documented nullable response fields. Preserving arbitrary legacy extra fields from `backend/routers/focus_sessions.py:103–112` requires a bounded full-document child query. Confirm the deployed Firestore composite indexes for generation/device filters and stable pagination.

The local image canonicalizer handles JPEG and PNG. Wire a decoder for WebP plus EXIF orientation and Pillow-equivalent resampling if required by the client acceptance matrix (`backend/routers/frame_requests.py:60–137`). Keep WebP uploads on Python until the adapter is available. Validate emitted photo bytes and dimensions against synthetic client fixtures before routing binary writes.
