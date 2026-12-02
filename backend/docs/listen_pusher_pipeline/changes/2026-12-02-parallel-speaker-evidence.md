# Speaker evidence: the per-unit waits side by side

One experiment, a per-account flag store rule, default off: `parallel_speaker_evidence`
(`config/reliability_experiments.py`). Off, the code path is the serial loop, unchanged.

## What was slow

Before a batch conversation's summary is written, the speaker step joins voices across its staged units and
names the owner and enrolled people (`utils/conversations/speaker_resolution.py` `_resolve_original_batch`,
which calls `utils/conversations/batch_identity_evidence.py` `load`). The summary prompt reads those labels, so
the step runs before the model call and the user waits for it after an End.

`load` handles one unit at a time. Per unit it makes, one after another: a reference read (one read-only
Firestore transaction), the result read and the audio read (each an authorisation read, an object metadata
read, a download and a second authorisation read), a fence check (the source recording's fence plus the
reference again), one voice-vector request per diarized label (`/v2/embedding`), and at the end three more
fence checks (one in `load`, two in the resolver). Nearly all of it is waiting on Firestore, storage and the
voice-vector service, so the step's time grows with the number of units: measured on three production Ends it
was 1.4 to 1.9 s per unit, and the phone's 10 s files make about six units per minute of speech.

A side finding: a pass that reaches its deadline (45 s) keeps nothing. Every fence check reads with the pass's
deadline, so the closing check fails once the deadline has passed and the conversation's speaker resolution is
`unavailable`. Serially that is reached at roughly 25 to 30 units, about five minutes of speech in 10 s files.

## What changes

`utils/conversations/batch_identity_parallel.py` `load` returns the same `BatchEvidence` for the same inputs.
Only the waits leave the caller's thread, onto `storage_executor`, at most
`CONVERSATION_SPEAKER_EVIDENCE_UNITS_AT_ONCE` units at a time (default 4, clamped to 1..8; 1 keeps the serial
loop):

- the reference reads, started ahead and handed to the unchanged `read_unit_references` in unit order (its new
  optional `load` argument is the only change in `final_pass_batch.py`);
- each unit's result and audio reads, started up to that many units ahead of the unchanged
  `decode_unit_evidence`, which still decodes one unit after another on the caller's thread;
- each unit's first fence check and its voice-vector requests;
- the closing fence checks.

Everything whose outcome depends on unit order stays on the caller's thread, in unit order:

- **Read allowance.** A concurrent read spends a private allowance no larger than what the shared one had
  left, and records the level each object and byte claim reached. When the decoder asks for that read, its
  spend is charged to the shared allowance in the serial order, so the byte or object ceiling refuses the same
  read it refuses serially.
- **Attempt allowance.** A unit's requests start ahead only while the units still waiting cannot use the
  allowance up even if every one of their labels asks. Otherwise those units are settled first and the
  allowance is cut on the exact count, as the serial loop cuts it. The cut falls on the same label and no
  extra request is made.
- **Evidence.** Cache hits and writes, the counters, the fresh-seconds accounting across overlapping units,
  the reasons, and the vectors per segment are applied one unit at a time in unit order.
- **Errors.** The first failing unit in unit order decides, with the same exception. On the two outcomes that
  keep a partial result (a read ceiling, an out-of-time voice-vector request) the units before it are kept
  and nothing of a later unit reaches the vectors, the seconds or the cache.

A cache key names one unit's reference, label and words, so no unit reads a key another unit of the same pass
writes.

## Where it can differ from the serial loop

- **Time.** Within the same deadline more units finish, so a long conversation that ran out of time serially
  (and kept nothing) can now be resolved.
- **Work after a failure.** Reads and requests already started for units after a failing one are discarded.
  That costs at most the units in flight, on a pass that fails either way.
- **A change during the pass.** Evidence that moves while the pass runs is refused in both; side by side the
  refusal can come from the closing fence check instead of the unit's first one. Nothing built on moved
  evidence is returned either way.

## Load on the voice-vector service

The number of requests per conversation is unchanged (one per unit label without a cached vector). What
changes is how many are in flight for one conversation: up to the units-at-once setting (default 4) instead of
one. A pass takes correspondingly less time, so the service's average load is the same and its short-term
peak per summarising conversation is up to four times higher. The client has no shared connection pool or
limit for these requests (`utils/stt/speaker_embedding.py` `extract_embedding_from_bytes`, one connection per
request, 10 s timeout, unchanged). Watch the diarizer's request latency and error rate on the first cohort and
lower the setting if they move.

The whole-conversation final pass (`run_batch_final_pass`), which runs after this step when it is admitted,
reads the units again one at a time and is not changed here.

## Tests

`tests/unit/test_parallel_speaker_evidence.py` runs one synthetic world through the serial loop and through
the new module and requires equal outcomes: the evidence (vectors, seconds, word seconds, counters, in the
same insertion order), the cache, the reasons, the error, and the speakers the resolver then assigns (ids,
owner and person, statuses, match scores, the stored cache). Cases: 6 and 12 units with two or three voices
recurring under different local labels, a single-voice unit, interleaved turns, units that overlap in time,
a v3 conversation holding its speech through a claim, cached labels mixed with missing ones, a failing
reference, result or audio read (expired, no job, transient, read ceiling, other), a failing or malformed
voice-vector answer, the attempt allowance binding at several points, the byte and object ceilings binding
mid-way, evidence or a claim changing during the pass, a deadline that passes mid-way, and shuffled arrival
order over many seeds with two to eight units at once.
