# Round 12 Developer API Captain handoff

The Round 12 stock replay passed 33 of 51 cases. The diagnostic replay passed 46
of the same 51 after applying the existing D1 transaction-marker allowance to
scratch copies. The corpus retains the raw Python read ceilings and every recorded
`then`. The lane requests the decisions and cross-lane changes below.

## Transaction marker read

The Go design calls for both the admission deletion check and the owner's
fenced read snapshot. Python generally reads the marker once at admission.
For the read-only snapshots in this slice, decide whether to apply the existing
D1 allowance per transaction attempt. Under D1 the comparator still counts
the admission lookup and each application read. The raw comparison found
17 read overruns. Thirteen additional cases passed when D1 was applied. Keep the
raw comparison visible alongside any approved comparison.

## Remaining implementation

| Case | Measured difference | Needed change |
| --- | --- | --- |
| `developer-api-conversations` | The staged conversation list drops the effective limit and has-more headers. | Have the gp-21 adapter and `cmd/internal/staging/developer.go` carry the released page metadata through to the Developer response. Cover card cursors and the filtered/transcript offset path. |
| `developer-api-missing-conversation` | Both implementations now return the same 404. Go bills 4 reads against Python's 2. With D1 Go still bills 3, including the tombstone lookup. | Have gp-21 confirm the tombstone is required for this surface, then either remove the extra read safely or have the Captain approve an explicit 3-read ceiling after D1 for this case. Keep the exact 404 body and zero writes/deletes/effects. |
| `developer-api-memories` | A valid app/key grant reaches the shared staging stub, which returns 503. Python returns 200 with an empty page and pagination headers. | Wire gp-23's canonical default-visible memory reader, category scan, 5,000-item window and versioned cache into the shared staging composition. |
| `developer-api-profile-unknown-parameter` | Python returns 400 before reading the profile. Go returns 200 and reads it. | Expose query parameter names through the shared `apix.Input` and preserve the released cache-buster exemptions. Apply enumeration to the sibling routes that reject or report unknown parameters. Access to named values already covers the reserved `query` parameter on the list contract. |
| `developer-api-screen-page-cursor` | Python emits one base64url envelope. The staged Go design emits a signed, two-part token. The rows and tie-break match. | Decide the mixed-serving cursor format. Prefer emitting and consuming the released owner/route/filter-bound cursor during the mixed window. If the signed format is approved instead, specify the cross-version continuation and rollback behavior before accepting Go's signed token as the expected output for this exact case. |

The test-only parityd composition now uses the Firebase bearer refusal contract for
all three inventory routes. The apid Firebase authenticator is shared and still
uses the first-party shape. Wire the inventory-specific bearer contract in the
shared shell before rollout. Keep the directory, cutover and daily cap gates from
the original [integration request](integration.md).

The stock mutation runner requires a passing baseline before it can score the
20 planned mutants. No `expect_go` entries are proposed for genuine transport,
pagination or memory implementation bugs.
