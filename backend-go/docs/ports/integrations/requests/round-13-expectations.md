# Round 13 integration parity expectations

Round 12 base `1961f51dd5922cf59c8846f17ddfb2c3e11849f0`. The Python corpus retains the
recorded answers. The isolated diagnostic tests the proposed expectations below.
Captain approval and registration are pending.

| Design departure | Case suffix after `integrations-` | Requested Go response | Maximum Go reads |
| --- | --- | --- | ---: |
| D-K1 | `invalid-integration-key` | JSON 404, `{"detail":"Integration not found"}` | 1 |
| D-I2 | `job-foreign` | JSON 404, `{"detail":"Import job not found"}` | 3 |
| D-A1 | `developer-pending-deletion` | JSON 403, `{"detail":{"code":"account_pending_deletion","status":"pending_deletion","retryable":false}}` | 2 |
| D-A1 | `developer-app-missing`, `developer-capability-missing`, `developer-not-enabled`, `invalid-due-date`, `search-empty-clamps-pagination`, `search-provider-unavailable` | Python status, body and headers | 3 each |
| D-A1 | `tasks-locked-preview` | Python status, body and headers | 5 |
| D-A1 | `conversations-filter-and-segment-limit` | Python status, body and headers | 6 |

The developer check reads the API key, deletion marker and app metadata. Tasks and
conversation reads also check deletion inside the owner transaction. Only those marker
reads account for the proposed budgets. All rows keep Python's Firestore write and delete
counts, effects, and document changes.

## Dependencies

- The memories owner needs to supply the canonical and historical read projection for
  `memories-locked-preview`. Round 12 leaves `Views.Memories` nil.
- The conversations owner needs to supply the integration projection for
  `conversations-filter-and-segment-limit`. Round 12 renders a stored summary missing its
  required overview as a conversation. Python skips it. The current owner view also lacks
  the full summary and transcript projection required by the route. Search success and
  hydration still require the owner search port and a recorder Typesense seam.
- The shared shell needs a route identifier on its authenticator input for
  `developer-memories-key-invalid`. That route's Python error is
  `Invalid integrationAPI key`. The authenticator currently receives the same app-id,
  query and header inputs on all four routes.
- The shared shell authenticates and reads the deletion marker before handler validation.
  Python rejects `developer-search-body-required` before any reads. A route-specific,
  side-effect-free validation step before admission would close the 0-to-2-read difference.
