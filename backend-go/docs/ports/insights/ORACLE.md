# Insights oracle

The draft corpus has 13 synthetic requests across all nine Go routes. The request bodies, seeded documents and rule IDs are ready for the Python recorder. Every case has `then: null` pending shared registration. The branch has no recorded parity score.

| Rule | Observable contract |
| --- | --- |
| `insights.advice_create` | Trim content. Apply defaults. Write under the authenticated owner. |
| `insights.advice_list` | Filter before applying the page window. Drop malformed stored records after paging. |
| `insights.advice_patch` | Preserve fields absent from the patch. Return 404 for a missing or malformed result. |
| `insights.advice_delete` | Delete one existing item and return 404 on a repeated delete. |
| `insights.advice_mark_read` | Mark all explicitly unread items in bounded commits. |
| `insights.wrapped_read` | Return the saved result, progress, and fixed public error text. |
| `insights.graph_read` | Prefer the canonical page. Bound the legacy view and fence citations. |
| `insights.graph_canonical` | Page visible catalog and assertion-backed records with a revision-bound cursor. |
| `insights.graph_delete` | Require confirmed absence of canonical authority at each bounded write. |

The stage uses extra Firestore reads for deletion and revision checks. Confirm the recorder's read-count accounting when registering the lane. The Go store projects the fields declared by the Python legacy node and edge document shapes. An extension that relies on undeclared stored fields needs a shared full-row query capability before cutover.
