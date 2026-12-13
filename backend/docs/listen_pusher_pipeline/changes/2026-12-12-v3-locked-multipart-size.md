# First multipart write for an oversized locked conversation

A locked conversation can exceed Firestore’s 1 MiB limit while its encoded transcript stays below
768 KiB and preserves every speaker placement. The builder now carries the measured document overflow
from the size check to multipart preparation. It keeps the published conversation and checks the
manifest and tail against the existing 900 KiB parent limit before committing any parts.
If the transcript cannot split or the parent still exceeds that limit, the original document-size
error identifies the row so the builder can set its pending source aside and drain other work.

The [multipart rollout and rollback rules](2026-12-01-v3-multipart-retirement.md) still apply.
Publication requires the existing writer and cohort gates. Reclamation stays off by default.
The [size regression tests](../../../tests/unit/test_v3_multipart_document_size.py) exercise both
storage modes, disabled publication and a smaller replan.
