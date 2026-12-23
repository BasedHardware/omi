# Keep a published Home card when its inline transcript fits as compact JSON

A finished card can exceed the document limit even when every field fits. A refusal also delays later
recordings for the owner. In the two hours to 09:15 UTC on December 22, 93 size refusals in the Cloud Run
stderr export named locked rows. The estimate exceeded the limit by at most 5% in 50 of them. Those are
attempts including retries. Neither the largest field nor the number of recoverable cards is known.

After the existing planning and speaker checks, the inline size check tries one smaller encoding of an
otherwise oversized locked card. It keeps the same JSON values, including protected speaker evidence,
uses UTF-8 directly and omits separator whitespace. The usual zlib and account protection still apply.
The builder verifies identical decoded JSON and both size limits before carrying those bytes to commit.
The final transaction checks the document again after privacy filtering and stamps. A failed rewrite
leaves the original refusal path in place.

No new flag or storage format. The existing transcript size cap controls this check. Multipart admission,
shared or public rows, recurring links and evidence choices keep their existing paths. Older readers
can open the inline payload. After rollback, rewriting it with the original encoding can exceed the limit
again. The compact_inline log counts successful sizing attempts. Confirm commits and visible cards
separately. Larger cards can still need multipart storage.

[Inline commit and refusal tests](../../../tests/unit/test_v3_locked_inline_size.py)

A speaker or translation edit can expand the inline transcript again. When an edit has an existing
derived card snapshot, its inline field grows and the estimated document needs space, the same
checked encoding can keep the edit within the limit. No extra database lookup. The edit still needs
space for its own new data. Other writers without the snapshot and older writers can hit the same limit.
