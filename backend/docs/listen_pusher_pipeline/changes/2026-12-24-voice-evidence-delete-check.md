# Voice evidence follows its conversation's delete

`upload_owner_evidence_cache` (`utils/other/storage.py`) reads the conversation's deletion tombstone before it
stores the per-conversation voice evidence object, and again after. A deleted conversation gets no object, and one
stored while the delete ran is removed. If the second read fails, the object is removed and the error raised, as the
owner-prompt cache already does. Live conversations keep their cache; the cost is two single-document reads per
upload.
