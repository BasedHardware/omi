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
the page in a read-only owner snapshot. A separate owner-fenced transaction
checks and writes the answer before the edge scan (`TestPageOfferCommitsBeforeEdges`).
The shell checks account deletion on admission. The offer rechecks the
marker in its write transaction. Without an offer, the read snapshot
checks the marker before returning (`TestReadForOfferFencesOwner`).
Document exhaustion after resolution returns a partial page. The ceiling is 1,536 documents.

The unit uses `REVIEW_SURFACE_MODE=on`, `ENCRYPTION_SECRET`, Redis for
`review:read`, and the same flags project and database as conversation
history. Production sets `DREAM_AGENT_ELIGIBILITY=paid`. An absent, blank
or unknown policy suppresses Dream questions on entity pages. The offline
recorder uses Python's default of `all` for an absent policy.
The production overlay requires `DREAM_AGENT_PAID_PERCENT`
to be absent (all eligible paid owners). Any binding, including an empty
value, refuses enabled page requests with 503, counted under
`review_entity_read`. The offline replay also exercises historical cohorts.
Match the Python Dream cohort, plan and history settings. Verify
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

## Conversation entities

Select `conversation-entities` locally with `REVIEW_SURFACE_MODE=on`. Its
own allowlist entry keeps the new GET separate from the deployed `review`
unit. The response contains up to four entity references. Explicit links,
speakers and workstreams have priority over citations. Python orders each
group by person last, case-folded name and ID, then reorders the selected
references for presentation. Its 100-candidate limit includes misses.

The projection uses at most 768 budgeted documents. A marker lookup that
cannot fit returns 503. Later exhaustion preserves resolved references
and sets `X-Omi-List-Truncated`. A free-history refusal returns 402. A stored
lock alone follows the existing Python visibility rule. Paging options
have no effect. A missing ID on a matching citation produces Python's
plain 500.

Before rollout, match the conversation reader's Firebase, Redis, flags
and history configuration, including `ENCRYPTION_SECRET`,
`REDIS_DB_PASSWORD`, `OMI_FLAGS_FIRESTORE_PROJECT`,
`OMI_FLAGS_FIRESTORE_DATABASE` and `MARKETPLACE_APP_REVIEWERS`. The route
uses the existing `review:read` limiter and activity hook. It needs owner
reads for conversations and transcript parts, deletion markers, profile
and device eligibility, speaker data, knowledge nodes, people, workstreams,
task workflow state and memories. Check the single-field index on
`memories.memory_id` and document-ID ordering on knowledge nodes.

Run from backend-go with the emulator scripts.

```sh
scripts/with-firestore.sh scripts/with-redis.sh go test -count=1 -v ./cmd/apidreplay -run 'TestConversationEntities|TestReviewReads'
```

The unrouted open-loop handler reads `OPEN_LOOPS_ENABLED` per request.
The values `0`, `false`, `off` and `no` return empty cards after trimming
and ignoring case. An absent switch leaves cards enabled. The existing apid constructor passes nil
directory and cell pools, so the spaces cases cover admission and errors
only. None of these requests reaches PostgreSQL. The two graduated
Review GETs have no Python handler at this revision.

To refresh, extract each of `cmd/apidreplay/testdata/{conversation-entities,review}.tar.gz`
into its own empty directory. Follow `parity/port_goldens/README.md` with
`record --unit <archive stem> --dir <directory>` and repack the JSON files
including MANIFEST.json at the archive root. The invalid-token fixture
uses Firebase's invalid-ID exception with the local development fallback
disabled. The history fixtures supply the same local flag payload on
both sides.
