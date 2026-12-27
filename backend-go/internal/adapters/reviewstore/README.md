# Review Firestore adapter

| Rule | Test |
| --- | --- |
| Project refs stay owner scoped, retain document order, and exclude stale generations and cancelled records | `TestFencedReviewReads` |
| Open loops use yesterday's fallback only when the resolved day's document is absent | `TestFencedReviewReads` |
| Account deletion prevents project reads | `TestFencedReviewReads` |
| A journal change that names a deleted conversation in its refs, edits, transcript correction or cleanup evidence is hidden. So is one that shows a rewritten or merged memory with a deleted conversation and none left | `TestJournalHidesChangesFromDeletedConversations` |
| A memory cleanup is hidden when the old or the new memory has a deleted conversation and none left. An ordinary cleanup is returned complete | `TestJournalHidesMemoryCleanupsFromDeletedConversations` |
| Speech quoted by a change that names no conversation is left out of the answer, with its title and reason, when a conversation was deleted since, counted from a day before the change. Otherwise the change is returned complete. Nothing is written | `TestJournalLeavesOutUnnamedSpeechAfterADeletion` |
| The journal cursor follows stored rows, so paging passes hidden changes without a gap or a repeat | `TestJournalPagesAcrossDeletedConversations` |
| A page with nothing to show is read past, so the first answer has live changes and a full walk returns each one once | `TestJournalReadsPastHiddenPages` |
| One request reads at most ten hidden pages, then returns an empty page with its cursor, and reads the profile once | `TestJournalStopsAfterTenHiddenPages` |
| A deletion marker that cannot be read fails the journal page, with a retryable 503 when a retry can help | `TestJournalFailsWhenAMarkerCannotBeRead` |

## Entity pages

The full-mode `entity-pages` unit stays separate from Review reads. The GET
can publish an encrypted identity question under `review_answers`. It reads
the page and answer in one owner-fenced transaction, scans edges before
staging the offer, and returns the partial page on document exhaustion
after resolution. The ceiling is 1,536 documents.

The unit uses `REVIEW_SURFACE_MODE=on`, `ENCRYPTION_SECRET`, Redis for
`review:read`, and the same flags project and database as conversation
history. Match the Python Dream cohort, plan and history settings. Verify
the existing indexes before rollout. The ordered queries use these pairs
with a descending time field.

| Collection | Equality | Time |
| --- | --- | --- |
| conversations | discarded | created_at |
| memories | subject_entity_id | created_at |
| memory_items | subject_entity_id | captured_at |
| action_items | workstream_id | created_at |
| review_proposals | status | created_at |

For a refresh, extract `cmd/apidreplay/testdata/entity-pages.tar.gz` into
an empty directory and follow `parity/port_goldens/README.md` with
`record --unit entity-pages --dir <directory>`. Repack the JSON files and
run `TestEntityPages` with the Firestore and Redis scripts. The recorder
and replay decrypt changed offer fields for comparison because encryption
uses a random nonce. The history cases supply the same local flag payload
to both implementations. No provider handles an entity request.
