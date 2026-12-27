# conversations-read: the read model for the conversation list and detail (SCA-9191)

This unit is the Go read model behind `GET /v1/conversations` and `GET /v1/conversations/{id}`. It is built from components under `internal/adapters/conversationviews/readmodel/`, each over the shared types in `readmodel.go`. The routes, the D4 admission, the folder embedding and the committed-view renderer are in [the conversations note](../conversations/DESIGN.md). This note does not repeat them. Python reference: the corpus `MANIFEST.json` (`python.commit`, currently `79afbb481ffd`).

## Component chain
What serves today: nothing in production. Merged into this branch, not yet routed:
- **I1** (#28675): the capture poll (`statuses=in_progress&limit=1&offset=0`, no cursor) through the list chain below, on the legacy Home arm without `homemode`.
- **I2** (#28679, merged 2026-12-15 as `70444ed22bf2`): the detail poll, `GET /v1/conversations/{id}?status_poll=1`. A `source=` read and every other detail shape answer `ErrUnsupported` and stay on Python. Its corpus: 26/26 poll cases through the handler, and the other 12 detail cases at `DetailBody` (lane R's 13 detail-path seeds included); Go bills fewer reads than Python on every case.
- **I3** (#28710, merged 2026-12-15 as `3262882c9565`): every `GET /v1/conversations` at offset 0 or with a cursor, in every Home mode, through `homemode` → the page fill (with `pagefill.Scout` while `OMI_LIST_LEAN_SKIP_ENABLED` is on) → `homeproject.ListRow` → the wire. An offset page stays on Python (`unsupported_shape`). Corpus: 48/48 list cases byte-equal through the handler, no case above Python's reads (homemode reads in the page's fenced read, `5cbe9b35b287`; windows stream and stop where Python's stream stops, `6cab0013841e`). The list's deletion check is the shell's gate at admission only, as Python's `get_conversations` checks the marker only in its auth dependency, for every shape (`apix` `admissionOnly`, SCA-9236). Its one Redis call is EXISTS (`homemode.Exists`): the store imports no Redis client.
- **Detail slice A** (SCA-9191, dark): the plain detail read, `GET /v1/conversations/{id}` without `status_poll`, translation parameters or `X-Omi-Recording-Detail: 1`, `source=` included, through the same `DetailBody` as the poll.
  - **Kept on Python by route rule:** the explicit open (header `X-Omi-Recording-Detail` exact `1`: a first-open receipt write and outline recovery), which the decode refuses before any read.
  - **Decided from row data.** Python enriches deferred rows on open. An admitted detail read can hand off after its snapshot through the [guard beside D1](../../../deploy/apid/README.md#poll-waves-p1-p2) (SCA-9171). A status poll hands off only for an unknown account date, through the guard beside P2. Other refusals include a paid owner's locked row (`paid_lock_heal`, David).
  - **Counting the enrichment refusals:** Python's `event=detail_enrichment_owed` WARNING line (#28741) counts them before any request reaches Go.
  - **Pending-audio card:** Plain detail without a source serves the owner's UUIDv5 on iOS and Android when the existing experiment and v3 Home admission agree. It reads up to three pages of 160 pending jobs and, only for a qualifying stretch, up to 100 recent v3 windows under one four-second deadline. A missing or represented stretch answers 404. Unadmitted requests use stored detail. The card is never persisted.
  - **Corpus:** every recorded detail case through the handler except the explicit open, which `TestCorpusDetailExplicitOpen` replays as a 503 before any row read. The 30 poll cases are recorded again without `status_poll` (`detail-open-*`), plus a deferred row in idle backlog and one already processing.
- I4 and I6 are open; I5 is cut.

Refusals on the served shapes. Apid forwards a request to Python only for the two detail reasons of `metrics.go` `forwardedReasons` (`omi_apid_conversation_detail_fallback_total{reason}` counts those). Otherwise `ErrUnsupported` answers 503 `{"detail":"Conversation projection unavailable"}` without `Retry-After` (`internal/api/conversations/unit.go` `responseError`), and a refusal answers the same body with `Retry-After: 2`. A shape stays on Python only if a URL-map rule keeps it off Go. Every refusal goes to exactly one counter, each series exported at 0 from startup (`metrics.go` `routeReasons`, `deferredReason`; `TestReadMetricsExportEverySeries`, `TestReadMetricsOneCounterPerReason`, `TestRefusalSitesListed`): `omi_apid_conversation_read_deferred_total{route,reason}` only for a shape a route rule excludes, `omi_apid_conversation_read_refused_total{route,reason}` for everything else, which holds a stage:

`conversations.ShapeReason(path, query, header, levers)` (`internal/api/conversations/shape.go`) answers, from the request alone, which of these a request can meet before any row is read. It assumes the process has Redis: a conversations unit started without `REDIS_DB_HOST` refuses every default-Home read (`redis_unset`), a deploy fault rather than a shape. It runs the routes' own `decodeList`, `decodeDetail` and `ListRefusal`, and every corpus replay checks it against what the route did (`checkShape`). The URL map's replay calls it.

| Reason | Route | Answer | Counter | Route rule that keeps it off Go | When | What clears it |
| --- | --- | --- | --- | --- | --- | --- |
| `unsupported_shape` | list, detail | 503, no `Retry-After` | list: deferred; detail: not counted here (`decodeDetail`, `unit.go:177`, answers it; the request metric's reason is `conversation_projection_unavailable`) | list: query `offset` not 0 (regex `^([+-]?0*[^0].*\|[+-]?)$` → Python, Lane A `ROUTE-SHAPES.md` row a); detail: header `X-Omi-Recording-Detail` exact `1` → Python (translation parameters: 0 requests a day, no rule) | a list page at offset > 0; on detail, a translation parameter, `status_poll` other than absent or `1` once, or the explicit-open header without `status_poll` | I4, I6 |
| `query_invalid`, `date_offset` | list | 503, no `Retry-After` | refused | none for `query_invalid` (open set); `date_offset`: a `start_date`/`end_date` offset regex, superset, not yet confirmed by Lane A | a parameter FastAPI answers 422 for (its body lists every invalid parameter); a date with a non-zero UTC offset, which Python keeps in the cursor scope | none needed: Python answers |
| `compact_rows` | list | 503, no `Retry-After` | deferred | header `X-Omi-Home-List-Transcript: 1` → Python (not needed while `OMI_INDEXED_LIST_READS_ENABLED` is unset) | `X-Omi-Home-List-Transcript: 1` while `OMI_INDEXED_LIST_READS_ENABLED` is on (compact Home rows, not ported) | porting compact rows |
| `cutoff_missing` | list | 503, no `Retry-After` | refused | none: owner data | a negotiated Home read with no stored cutoff: Python certifies and creates it (a write) and answers indexed | the cutoff existing |
| `redis_unset` | list | 503, `Retry-After: 2` | refused | none: apid config | the default Home on an apid with no Redis configured (`REDIS_DB_HOST`) | mounting Redis |
| `cursor_lever_partial` | list | 503, no `Retry-After` | refused | none: lever config (every list request refuses while the lever is partial) | `conversation_list_cursor` is neither 0 nor 100 | the lever at 0 or 100 |
| `pending_audio_card` | list, detail | 503, no `Retry-After` | deferred (list); refused (detail) | list: header `X-App-Platform` ios/android on a request with no `cursor` that is not the capture poll → Python (superset); detail: none (the card id is a per-owner UUIDv5) | detail: status poll of the owner's pending-audio-card id; list: the first page of a v3 Home for `X-App-Platform` ios or android, which Python's flag store may lead with that card | porting or retiring the remaining shapes |
| `pending_audio_read_failed` | plain detail | 503, `Retry-After: 2` | refused | none | a failed or late pending-audio lookup cannot justify removing the phone's row | a successful read |
| `enrichment_owed` | detail | Python handoff on eligible GETs, otherwise 503 | fallback or refused | D1 fallback header after read | a deferred row Python would enrich on this read (counted on Python before staging by `event=detail_enrichment_owed`, #28741) | enrichment leaving the read path (Decision 2, David) |
| `admission_unread` | list, detail | 503, `Retry-After: 2` | refused | none: row data | Detail (`readAdmission`, `detailpoll.go`) and list (`listAdmissions`, `listadmission.go`: `read_admissions(uid, rows, budget=budget)`, `routers/conversations.py:1664`; the page's pending rows 30 a query, at most 256 job reads, each query billed `max(1, jobs)` and charged to the page budget), on the `prod` and `dev` stages, three conditions where Go cannot prove Python's answer: (1) the batch-job read (`read_jobs`, at most 256) fails or a job does not decode, where Python degrades to no admission; (2) the row id is not a non-empty string; (3) `home_transcription_max_age_seconds` reaches back to the epoch, where Python's `_recent` tells a missing job clock from 0 and Go cannot. Otherwise the admission is read and served: `detail-admission-held-poll` and `-processing-poll` equal Python through the handler, `detail-admission-held`/`-processing` at `DetailBody` (#28701), and `home-admissions-dev` through the list handler (I3) | (1) a job read Go can prove; (2) none expected: the id is the Firestore document id; (3) a max-age below the clock |
| `marker_unread` | list, detail | 503, `Retry-After: 2` | refused | none | the read of a row's `deleted_conversations` marker failed (on detail, with the row in the same batch), so nobody knows whether the owner deleted it. Python answers 503 too (`ConversationMarkersUnavailable`). A request the client cancelled is not counted | a successful read |
| `deletion_unread` | detail | 503, `Retry-After: 2` | refused | none | the read of a V3 card's recordings, their `deleted_conversations` markers or the owner's pairing failed, so nobody knows whether part of the card was deleted. Python answers 404, which the apps take as a deleted conversation. A request the client cancelled is not counted | a successful read |
| `pairing_unknown` | detail | Python handoff on eligible GETs, otherwise 503, `Retry-After: 2` | fallback or refused | P2 and D1 fallback header after read | a capture whose clock is not trusted, of an owner with no pairing and no `created_at`: only Firebase Auth dates the account, and Go does not ask it | the owner's document carrying either date |
| `paid_lock_heal` | detail | Python handoff on eligible GETs (no query, or only `source` and `include_discarded`, once each), otherwise 503 with no `Retry-After` | fallback or refused | D1 fallback header after read | a paid, active owner's locked row, which Python heals with a write | the paid-lock heal leaving the read path (David; `int-detail-heal-hard-stop`) |
| `v3_unopened_open` | detail | Python handoff on eligible detail GETs; a read that cannot be handed off is served by Go without the promotion, as before | fallback | D1 fallback header after read | a deferred first summary (`v3_unopened`) read by a GUI open: no `X-Omi-Recording-Detail` and `X-App-Platform` not ios or android. Explicit opens already route to Python. Python promotes it (a write) and answers `tile_state: writing` | the promotion leaving the read path |
| `live_recap_cohort_unset` | detail | Python handoff on eligible GETs (no query, or only `source` and `include_discarded`, once each), otherwise 503, `Retry-After: 2` | fallback or refused | D1 fallback header after read | `CONVERSATIONS_V3_LIVE_RECAP_COHORT` not mounted for apid and the cohort decides the row | the chart mounting the value (Lane A) |
| `subscription_unparsed` | detail | 503, `Retry-After: 2` | refused | none: row data | a locked row whose stored subscription Go parses differently (`int-subscription-odd-period-end`) | parsing those forms as Python does |
| `subscription_unread` | detail | 503, `Retry-After: 2` | refused | none | the subscription read for a locked row failed (Python answers 503 too) | none; transient |
| `id_unaddressable` | detail | 503, `Retry-After: 2` | refused | none | an id Firestore cannot address as a document path (`docstore.ErrPath`) | docstore addressing that id |
| `unprovable`, `wire_unproven`, `refill_nontimestamp` | list, detail | 503, `Retry-After: 2` | refused | none: row data | a stored value or wire form Go cannot reproduce exactly; recorded: a UTF-16 multipart transcript part, which Python's `json.loads` transcodes and serves (`detail-poll-unprovable-utf16`, `scripts-unprovable`). A UTF-8 BOM part is served equal to Python, and an unprovable part beside a failing one answers Python's 500 | `int-unprovable-sites`, `int-wire-unproven`, `int-refill-nontimestamp` |

Where Python raises (`transcript_unavailable`, `rowprep_raises`, `visible_raises`, `wire_invalid`, `home_raises` for any `homeproject.RaiseError`), Go answers Python's 500. These count in `refused_total` too: no route rule excludes them, and a 500 Go raises where Python does not is a user-visible error the stage gate must see.

- **List:** `ListRequest` (with `SourcesSent`) → `homemode` (legacy or indexed Home, cutoff) → `convstore.New(tx, owner, &budget)` → `pagefill.Fill`, with:
  - visibility: `rowvisible.Visible`;
  - prepare: `storedcodec.Transcript` → `rowprep.Prepare`, given `rowfacts` and `voicefacts`;
  - cursor: `pagecursor`.

  Then `homeproject.ListRow` → `convwire.EncodeList`.
- **Detail:** `detailread.Resolve` (deletion marker, sync bridge, `disclosure.Allowed`) → decode and `rowprep` → `disclosure.Project` (a reduced card goes to the wire as it is) → `detailread.LiveSummary` → `homeproject.DetailHold` → `detailread.PresentNoteSections` → `convwire.Encode`.
- Components import only `readmodel` and allowed platform packages, never each other (archcheck roles). Only the integration in `conversationviews` composes them.

## Rules
1. **Budget.** There is one `*readmodel.Budget` per list request. Only `pagefill` charges the rows that `Window` and `Hydrate` return, row by row as Python's `budgeted_stream_iter` does. `convstore` charges only `Get` and `Photos`, +1 per existing document; `Subscription` charges nothing, because Python reads it outside the list budget (the list path's lock heal, `routers/conversations.py:1651`, and the detail path, which has none). The multipart part loader charges every part the manifest names, misses included, before it reads, as `transcript_multipart.load_parts` does; running out records `ErrBudgetExhausted` and the page is cut there. Nothing on the detail path checks the budget. A spent budget truncates the page, as Python's `_PageFill` does; it is not an error. **Lean refill:** `OMI_LIST_LEAN_SKIP_ENABLED` unset means on in Python (`database/conversations.py:1483-1485`), so a budgeted read without `include_discarded` refills through `_Scout`; Go's is `pagefill.Scout`. The capture poll passes none: its scout hides only tombstones, which the full predicate also hides, and a page scans at most `limit + 512` rows, so its rows, cursor, has_more and headers match and only the internal document count differs (Go charges less). Home reads must pass `pagefill.Scout` under Python's three conditions.
2. **Python raises → Go does not serve the row.** Where Python raises (a 500), the component returns a typed error and the whole request fails, never a skipped row.
3. **Go cannot prove the bytes → a typed, counted refusal**, never a guess.
4. **Cost.** Go bills no more Firestore reads per request than Python's recorded `then.cost`. Known allowance: `int-window-500-boundary`, at most +1.

## Error mapping
| Component outcome | Answer |
| --- | --- |
| `pagefill.ErrUnsupported`, or any shape outside the served gate (for example `offset > 0`) | `conversations.ErrUnsupported`: 503 without `Retry-After`. It stays on Python only where a URL-map rule keeps it off Go (the table's route-rule column); otherwise the user sees the 503 |
| Python-raises (`rowvisible.ErrPythonRaises`, `*homeproject.RaiseError`) | 500 for the whole request |
| Go-refuses (`convwire.ErrUnproven`, `readmodel.ErrUnprovable` including storedcodec's `unprovable` transcript outcome, non-timestamp refill, odd subscription period end, locked list `structured`) | 503 `{"detail":"Conversation projection unavailable"}` with `Retry-After: 2`. Python never answers these rows this way; the body is the unit's existing 503 text, and clients act on the status. Open: the stage gate stops on any count |

## Counters
In code since I1 (`internal/adapters/conversationviews/metrics.go`):
- `omi_apid_conversation_read_refused_total{route,reason}`: every refusal and raise no route rule excludes; holds a stage;
- `omi_apid_conversation_read_deferred_total{route,reason}`: list `unsupported_shape`, `pending_audio_card`, `compact_rows` only;
- `omi_apid_conversation_read_truncated_total{route,cause}` (cause: `documents`, `deadline` or `loader`);
- `omi_apid_conversation_capture_ranges_total{outcome}` counts capture list rows prepared with stored line ranges (`ranged`, `changed`, `malformed`, `claim_kept`). Each outcome starts at zero.
- `omi_apid_conversation_home_fault_total{fault}`: each degraded Home negotiation read (`homemode.Facts.Faults`: `marker_read`, `cohort_read`, `cohort_malformed`, `holdout_unknown`), Go's own counter (Python's `record_fallback` counts only the holdout read, as `feature_flags` `v3_holdout`); counted once per request, after the transaction.

Every route/reason series of the first two is exported at 0 from startup.

## Open decisions
**The Home cutoff write.**
- **What Python writes, and when.** It creates `users/{uid}/home_list_index/cutoff`, with `{cutoff, certified_at: SERVER_TIMESTAMP, version: 1}` (create-if-absent, `database/home_visibility_index.py:281`).
  - It does this on the first negotiated default-Home read for an owner who has none.
  - A negotiated read carries `X-Omi-Home-Page-Mode: auto` (a first page) or `indexed` (a cursor page), from a v3 owner who is not held out, with the index on and past the writer fence (`routers/conversations.py:1536-1544`).
  - The cutoff is the later of the owner's newest `created_at` (one probe read, `:215-237`) and the writer fence.
  - A malformed or future `created_at` stores nothing and answers legacy.
  - Once stored, it never moves.
  - The legacy audit creates it too. A default-Home read that does not negotiate, from a v3 owner in the audit bucket (`home_visibility_index.audit_enabled`; `OMI_HOME_VISIBILITY_INDEX_AUDIT_PERCENT` is 100 in prod), calls `cutoff(uid)` and creates the document if it is absent (`routers/conversations.py:1585-1587`). The audit only counts rows in metrics (`audit`, `:304`), so that read's bytes do not depend on it.
- **What breaks without it.** apid writes nothing, so it refuses these requests (503, `cutoff_missing`).
  - On the audit path apid serves the legacy page and skips the write (and Python's miss read). For an owner whose default-Home reads go to Go, the cutoff is created later, by their next negotiated or audited read on Python, with a later value. No response changes, and once created it never moves; the audit metric loses Go-served pages. The question below covers this write too.
  - It could answer the one request with the same bytes. But with nothing stored, the next request recomputes the cutoff, and after a new conversation lands the cutoff moves: an indexed paging session, whose cursor is bound to the cutoff, restarts at page one.
  - Only the Flutter app sends the header, and a route rule keeps those requests on Python. So the phone app's whole Home list stays on Python while this write is Python's, and with it the `pending_audio_card` first page.
- **Cost in reads.** Python's first read costs:
  - one document read (the miss);
  - one probe read;
  - one create (a write).

  After that, each request costs one document read, or none when the pod has it memoized. A read-only Go would pay the miss and the probe on every request for as long as no document exists. The write happens once per owner.
- **The question.** May apid's list route make this one create-if-absent Firestore write? It needs the write role on a read route, and the route stops being a pure read.

**The offset bookmark write.**
- **What Python writes, and when.** It SETs the Redis key `clbm:{uid}:{scope}`, TTL 900 s, holding zlib-compressed JSON `{"v":1,"pages":[[start,[[created_at,doc_id],...]],...]}` for the last four pages (`database/conversation_list_bookmarks.py:239-258`).
  - It does this after every offset page that scanned rows, except a one-page list at offset 0 (`database/conversations.py:1772`).
  - Either per-uid lever, `conversation_list_bookmark` or `conversation_list_bookmark_shadow`, turns it on (`plan_for`, `:272-287`).
  - The next offset page in the same query scope GETs the key (`:203`). If a stored row sits at position `offset - 1`, that page proves it with one `count()` aggregate in a read-only snapshot and starts after it, instead of skipping `offset` rows (`:371-416`).
- **What breaks without it.** No response bytes change: the proof guarantees the same rows. What changes is cost.
  - Without a bookmark, an offset page bills every skipped row: offset N costs N reads plus the page.
  - With one, it bills one read per 1,000 counted entries plus the page.
  - A page Go serves without writing leaves no bookmark, so the page after it (on Go or on Python) pays the full offset. Go would then bill more than Python, which rule (b) forbids.
  - Offset pages are 23% of the non-capture Home-list reads (TRAFFIC-SHAPE.md, 24 h).
- **The question.** May apid's list route write this one Redis key, in Python's exact format? That is a Redis write on a read route, and the no-Redis-write test would allow exactly this key. Without it, Home offset pages stay on Python by route rule. The port without the decision is 16–22 h: the bookmark component, a `count()` read, offset support in pagefill, the Redis GET and SET, and the lane R cases.

## Cut or deferred
- **Not ported:** `retry_wire`, which is unreachable on GET: its only caller on `origin/main` is `backend/routers/conversations.py:1197`, inside `POST /v1/conversations/{conversation_id}/reprocess`.
- **Stays on Python:** the explicit open (`X-Omi-Recording-Detail: 1` without `status_poll`) and on-open translation, which write.
- **Cut:** C8 `listbookmark` and offset pages. `readmodel.Anchor` stays nil, so `Plan` and `Fill` keep their signatures for C8's return.
- **Deferred:** the Home list stays capped pending the paid-lock decision, and detail stays at partial weight until the paid-lock heal leaves the read path (`int-detail-heal-hard-stop`).

## Implicit state
- Python creates `users/{uid}/home_list_index/cutoff` on first indexed use, a write Go does not make. With no cutoff, Go answers legacy Home, which is Python's own answer without one, and counts it.
- The transcribing hold is derived at read time from row stamps and the clock (`transcribing_hold.deadline`: a 24 h bound from the pending, deadline or episode stamp, moved by `record_admitted_at`). No job or cache lookup is involved.
- Python's `read_admissions` is live only on the `prod` and `dev` stages (`OMI_ENV_STAGE`, `utils/sync/stage.py`). Detail reads `batch_pipeline_{stage}_jobs` only where the hold's answer turns on the admission, a subset of Python's reads; recorded on `dev`.
- A cursor is a stateless signed token: an HMAC under `ENCRYPTION_SECRET`, with the query scope hash and a TTL. Each side decodes the other's tokens (`internal/adapters/conversationviews/readmodel/pagecursor/testdata/crosscheck.sh`). Byte equality is open for a row Python deep-copies before minting, where Python writes a 6-digit stamp (`int-cursor-deepcopy-6digit-stamp`).
- Home mode reads the Redis keys `conversations_v3:client_capable:{uid}` and `episodes:client_seen:{uid}` (EXISTS), and never writes them; a failed read is Python's fallback (`homemode.Fault`). The list makes no other Redis call. Python's list also writes Redis, which Go does not: `clbm:{uid}:{scope}` (the offset bookmark, `conversation_list_bookmarks.record`, on a page-one read with `has_more` while `conversation_list_bookmark` is on; never authoritative, so a missing entry only costs Python an offset page), the paid-lock heal's credits signal (Go serves the locked row, Decision 1), and the deletion-marker cache (the gate's, not the list's).
- The list's pending set is `_pending_admission` exactly: `homeproject.DetailHold` applies an admission only to a pending row and always writes `transcription_admission`, so Go probes each row with both admissions.
- The list serves locked rows locked: Python's paid-lock heal (a write) is not ported, and Decision 1 caps the list until it is decided.

## Crash and race table
The read path writes nothing, so a crash at any step leaves no state, and a retry re-reads. The lock, deletion, part-rewrite and visibility interleavings are in [the conversations note](../conversations/DESIGN.md#crash-and-race-table).

| Interleaving | Durable authority | Result and retry |
| --- | --- | --- |
| Rows change between a cursor's mint and its use | the stored sort key the token names | the next page resumes after that position, as in Python |
| The hold deadline passes between two reads | row stamps and the clock | the next read shows `Couldn't transcribe`; no write either way |
| Python creates the cutoff during a Go read | the cutoff document in Go's snapshot | absent → legacy and counted; the next read is indexed |
| The budget or deadline runs out mid-page | none (request-scoped) | a truncated page; the client pages on |

## How parity is proven
The proof is `backend-go/parity/corpus/conversations-read/`: recorded-Python cases with `then.taps` at every component boundary, unpacked per component to `readmodel/<pkg>/testdata/goldens/taps.json.gz`. Each component's test scores its taps at 1.00. To re-record or check, run from `backend/`:

`../backend-go/scripts/with-firestore.sh ../backend-go/parity/port_goldens/conv_record.sh [--check]`

`parity/port_goldens/conv_cases.py` generates the cases (seeds through Python's write encoder; synthetic owners only), and `readmodel/readmodeltest` loads the taps in Go.
