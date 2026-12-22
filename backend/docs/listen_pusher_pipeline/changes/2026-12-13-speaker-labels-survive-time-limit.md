# Long conversations keep their speaker labels when the 45 s limit runs out

Contract: [batch identity evidence](../../operational/batch-identity-evidence.md).

## What changed

- **Lookups run in parallel.** `read_unit_references` reads the first unit alone (it fills the privacy memo), then
  the rest on a pool of 8 plus the calling thread. Each unit still gets its own complete `load_reference`
  transaction with every ownership, privacy, sharing and deletion check, and any refusal still refuses the
  conversation. New helper: `utils/conversations/unit_fanout.py`. New pool: `batch_identity_lookup`.
- **A check reads all source recordings at once.** `source_scope` read them one at a time, for every unit, with no
  timeout. It is now one BatchGet (`source_recording_fences`) bounded by the time left.
- **The re-check never waits for a busy pool.** `check_all` uses the same helper, so the calling thread checks units
  itself while the shared pool serves other conversations. It stops at the first refusal.
- **The reserve uses the time per parallel round of the lookups**, not the time of one lookup on its own. The fixed
  part goes from 3 s to 4 s. The cap stays at 40% of the limit.
- **The cache upload is skipped when it no longer fits.** The upload needs a second re-check after it. If both do not
  fit, the re-check that just passed is the last step before publication, as it already is when nothing was embedded.
- **A request cut off by the deadline counts as running out of time.** An embedding or storage read stopped at the
  decoding deadline raised `httpx`/`requests` timeouts that discarded the whole run. Earlier units are now kept.

The 45 s limit is unchanged, and so is the re-check: if it refuses or cannot finish, nothing is saved.

## Why

ro-prod, `resolver_exit` on the revision carrying #28364, 2026-12-13 16:44–23:50Z. `failed` rows are all logged and
other rows are sampled at about 10%, so the shares below weight the other rows by 10:

- 777 of about 13,400 batch runs (5.8%; 13.5% from 40 segments up) lost every label in the re-check. 404 of them had
  already passed the first one and died in the second.
- About 80 more spent the whole limit on lookups, and 43 lost everything to an embedding timeout.
- One round of 8 parallel checks took 2.1x (p50) to 5.4x (p90) the single lookup the reserve was based on.
- Voiceprint load, grouping and upload together: p95 2.6 s, p99 5.7 s.

## Evidence

All read-only, with a write guard on every client. The real resolver ran on real units, with the waits replayed at
each run's own production pace. 57 conversations of 40+ segments, one per account:

| | before | after |
|---|---|---|
| lost every label | 30 | 1 (a real refusal: part of it belongs to a merged conversation) |
| owner segments labelled (2,547 with no limit) | 649 | 1,415 |
| voiceprints finished (8,051 with no limit) | 1,721 | 3,890 |
| lookups, p50 | 10.7 s | 3.4 s |
| whole run, p50 / max | 44.7 / 47.5 s | 40.5 / 43.0 s |

Share of runs that fail in the re-check, with each production outcome weighted by how often it occurs (22 more
conversations under 40 segments were replayed for this):

| | production, sampling corrected | replay before | replay after |
|---|---|---|---|
| 40+ segments | 748 of 5,549 (13.5%) | 17.1% | 1.2% |
| under 40 | 29 of 7,865 (0.4%) | 0.3% | 0.3% |
| all | 777 of 13,414 (5.8%) | 7.3% | 0.7% |

What remains after are the runs that production refused with time to spare.

## Load

- **Cap.** The lookup pool has 8 threads per process, shared by every run in it, and each run also reads on its own
  thread. One run makes at most 9 lookups at once and N runs at most N + 8; before, N runs made N. backend-sync admits
  20 requests per instance, so 28 at once instead of 20. On any other host the increase is the same 8.
- **Why 8.** It is the size of the re-check pool, which already runs the same reads in production. A lookup took about
  8 ms of CPU on a Mac, so at production pace 8 threads keep up to about one core busy.
- **Storage errors.** No 429, 503 or other refusal from Firestore or GCS, old or new. Every failure was a timeout on
  our side. Failures are counted per attempt, so a retried one would show too. Live reads from a Mac, where each read
  is about 2.5 times slower than in production:

| | before | after |
|---|---|---|
| 57 conversations, 4 at a time: Firestore requests / timeouts | 35,164 / 51 | 59,238 / 20 |
| GCS answers / timeouts | 849 / 6 | 2,151 / 6 |
| lookup p50 / slowest | 0.50 / 4.9 s | 0.60 / 5.9 s |
| 20 conversations looking up at once: most reads at once | 20 | 28 |
| Firestore requests / timeouts in 45 s | 11,039 / 19 | 12,362 / 26 |
| lookup p50 / slowest | 0.63 / 6.0 s | 0.72 / 7.2 s |

The first case ran twice: 19 and 22 of 57 conversations kept labels before, 55 and 53 after.

## After release

`event=owner_recognition_diagnostics kind=resolver_exit` with `'stop_stage': 'revalidation_s', 'stop_reason':
'failed'`. Those rows are all logged; multiply the sampled rows by 10 for the denominator. The raw share reads about
31% before this change (50% from 40 segments up). The unsampled warning next to it is
`event=batch_identity_evidence outcome=unavailable exception_type=ArtifactReadLimit`.

## Not covered

Decoding is now what limits a long conversation (about 0.7 s a unit, one at a time), so most long ones are still
partial. A voiceprint load that outlasts the reserve still loses the run, and so does one whose first unit takes most
of the limit to decode (1 of the 22 short conversations: 26 s).

When reads are very slow the larger reserve can leave no time for audio. In one of the two live runs, one conversation
that kept labels before lost them: 24 s of lookups, then 18 s reserved. This did not happen at production pace.
