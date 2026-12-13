# Capture/speaker/notes refactor integration history

Part of the [Listen + Pusher pipeline](../listen_pusher_pipeline.mdx).

## Capture/speaker/notes refactor integration

The integrated composition and rollback contract is documented in
[capture/speaker/notes refactor](../capture_speaker_notes_refactor.md). The app-client
surface now includes authenticated coverage queries and boundary-evidence intake;
wire generation owns OpenAPI, Dart, Swift and TypeScript outputs. Live speaker
suggestions include explicit `is_user`, and committed capture events preserve
channel, epoch and recording-session identity. These additive fields are ignored
by clients until their opt-in paths serve.

Notes enforce speaker identity independently of the packet rollout. The output
contract carries the original speaker-authority map separately from prompt
roster inference. A People spelling or `search_people` hit cannot identify an
unresolved speaker: a resolved binding or an affirmative owner correction must
corroborate it. Calendar/tile attendance and the account profile do not bind a
voice. Model-authored evidence
lines do not authorize identities. Unsupported participants are removed and their
names become “a speaker” across visible notes, tasks and events; names actually
heard in speech remain hedged, without expanding them from the People catalog.
Unverified names never lead the title. The agent gets an evidence send-back;
static enforcement also covers exhausted budgets, salvaged submissions and the
one-shot fallback before persistence. Regression: the 2026-10-23 empty-evidence
packet incorrectly named Michael Liebmann as an unresolved counterpart.

Live durability → coverage ledger → committed event is the custody ordering.
LISTEN's raw archive commits at its 60-second/boundary/4096-frame windows and
disconnect tail. The one-second relay neither awaits storage commits nor
flushes an active pack. Transcript persistence and live STT
delivery continue at their existing cadence. Coverage snapshots coalesce by
conversation and reach the coverage ledger/client only after all original
frames accepted at that snapshot's checkpoint have immutable receipts. This
also fences out-of-order success behind an earlier failed window. Up to 32
conversation snapshots can wait; overflow withholds coverage ACKs rather than
discarding audio or releasing WAL. Audio-only WAL release waits for pack
completion plus storage latency; coalesced coverage can include the next pack
and retain WAL into the following active window. Idle partial windows wait for the next boundary or
disconnect. See [durable audio custody](../runbooks/audio-durable-outbox.md).
With cloud-storage consent, an archive that accepted no frames cannot certify
coverage. Missing/disabled cloud-storage consent follows the pre-custody
transcript receipt contract: coverage ledger/ACK publication follows the
successful durable transcript transaction, with no audio receipt or archive
obligation. This avoids waiting forever for a consent-forbidden upload.
Continuation uploads stage encrypted chunks by deterministic session and index,
retain incomplete/expired assemblies for client retry, and only return a completed
receipt after durable projection. Tombstone-first deletion purges staging even
without a conversation parent; seven-day expiry is checked at assembly, with
physical Firestore TTL activation required before serving.

Merge jobs share the finalization outbox. Admission is atomic across every source;
epoch renewal fences stale workers. Correction transfer atomically seals the
irreversible boundary, so recovery either rolls back preparation or replays only
source cleanup. Empty quiet checks retain their durable successor until the
lifecycle owner's content/lease-fenced delete succeeds. Notes/episode prompts use
L2 roster priors and L3 rendering/language authorities; notes cache identities
include effective packet selection and version. Cloud Run metric export includes
the refactor families while retaining the prerecorded-language gate allowlist.

Agentic notes reuse identical read lookups within one conversation and batch
unresolved People names with `search_people(names=[...])`. Calendar overlap,
conversation-window screen rows (with the same messaging-text exclusions), and
up to 12 matching People records live in the conversation's cached evidence
packet. Prefetched evidence counts toward the investigation floor; lookup caps
stay 6/10/15 by transcript tier. People records remain spelling/relationship
evidence, never voice bindings. The per-call
`CONVERSATION_NOTES_AGENT_LOOKUP_EFFICIENCY_ENABLED` kill switch defaults on;
false/off/0/no restores legacy packet, prompt, schema and charging. Attribution
stays split in both modes: `lookup_cap` requires a refused lookup, while a
rejected submission at the cap uses `submission_rejected_at_cap`.
`omi_notes_agent_duplicate_lookups_total` and
`omi_notes_agent_refused_lookups_total` count both cases by bounded tool name.
Cache hits are free in both the lookup budget and shaped-loop tool-call budget,
including repeats within one batch; model turns, token cost and wall time remain
bounded. Other shaped adapters retain the default charge of one slot per call.
People batches sort and deduplicate names before the 12-name cap and explicitly
report any dropped names. Prefetched replies use the live tools' result clip.

### Wave 2 evidence and consumers

The nine wave-2 percentage controls share the `capture-speaker-notes:wave2`
account bucket in `config.refactor_modes`. Equal percentages select the same
accounts across producers and consumers, and larger steps contain smaller
ones. Digest admission remains additive; `off` overrides both. Other mode
families and sampled shadow writers retain their existing salts. Deploy this
parser consistently before a percentage ramp.

For accounts serving `SPEAKER_EVIDENCE_MODE`, conversation memory formation
accepts only a prompt-local copy of segments with a unique trusted owner cluster
and a positive producer match (`conversation_voice` or
`speaker_evidence_v2`) plus `speaker_identity_status=user`, or an explicit manual
owner label. A legacy `is_user` boolean, carried label, unavailable/ambiguous
identity or contradictory owner clusters cannot authorize memory formation.
No eligible speech means no paid eager extraction and no empty replacement of
earlier memories. Quote grounding and the extraction fingerprint see the same
filtered input; notes, tasks, retained transcripts/audio and explicit external
text intake keep their own inputs and authorities. Shadow/off and accounts
outside the aligned serve cohort retain their existing memory input. Measure
admitted and withheld memory sources per day before expanding the cohort.
The deployment-wide canonical mutation readiness fence remains unconditional.
The looser live-embedding operating point alone is insufficient; V2 provenance
requires its actual owner candidate to be label-eligible and confident.
In `omi_media_noise_shadow_total`, `check=owner_memory_source` counts admitted
(`agree`) versus fully withheld (`disagree`) serving-cohort source attempts.
`check=owner_memory_segments` counts included/excluded segments with the same
outcomes. These are aggregate attempt volumes, including retries, not unique
created memories or labeled speaker correctness. Compare daily windows and
existing memory creation telemetry before expanding; an absent series is unknown.

V2 manual evidence records the segment IDs its receipt binds. A short excerpt
contributes only its own speech duration to media admission, never its whole
voice's duration. Old evidence without that scope abstains from exclusion.
Explicit restore and its persisted user-kept marker reach classification before
the media minimum, so later reprocessing cannot hide a restored card again.

Notes do not bind a likely speaker suggestion to a name: likely and unknown
voices remain anonymous, with statements attributed as "someone said". A narrow
notes-only exception supports the one remote voice on a desktop call when capture
already identifies the owner, there are exactly two same-scope speaker clusters,
and in-call screen rows contain exactly one credible human remote tile name and
no agent tiles. The packet supplies `screen_speaker_bindings` with the speaker key,
name and screen evidence for the notes participant citation. This does not change
People records, stored speaker labels, or voice identity. Calendar invitees,
profile pages and legacy screen listings alone cannot authorize this exception.
Only stored screen-activity rows authorize `participant_sources.observed_call_tiles`:
create/process and meeting-upload requests strip caller-supplied provenance. The
resolver discards earlier tile evidence and recomputes it from the current screen
read. Tile provenance stores names only; meeting GET endpoints omit that internal
source. Without synced screen evidence, attribution stays anonymous.
The gate abstains when the roster/calendar has multiple remote humans, including
namesakes. Duplicate tile labels also abstain. Tile persistence uses the latest
call window and five minutes of sightings; a name must still appear in the latest
frame, and a new label cannot lose to an older label's vote count. The captured
owner's key comes from its owner-marked cluster; conflicting display mappings
abstain. Both agentic and one-shot packets carry the same explicit binding.
Both screen extractors exclude all observed app/window titles and browser-tab OCR
above a Meet address; owner filtering also runs after roster/email extraction.
The shared call-tile vectors pin the 10-28 incident lists in Python and Swift.

Shared prompt roles (`utils/conversations/owner_attribution.speaker_role_map`)
now require positive owner/manual evidence and scope-qualified cluster IDs in
both current and legacy notes, memory quote-source checks, and task role labels.
Contradictory/mixed clusters stay unbound, regardless of row order. A manual
segment correction applies to that segment only; it cannot label unconfirmed
siblings. Multiple positive owner clusters remain unresolved. All source text,
stored speaker keys, UI labels and manual corrections are retained.
An evidence-authoritative `SpeakerMap` also prevents downstream calendar/roster
elimination from filling an unresolved voice. Calendar context is retained and
the existing mixed remote-channel demotion still applies; switch-off keeps the
previous prefix behavior.

`SPEAKER_ROLE_PROJECTION_ENABLED` is the one default-on kill switch at the role
projection boundary (`false` restores the previous consumer behavior). There is
no per-consumer rollout mode, confidence-prior change, new model or paid pass.
Both memory paths share unique quote grounding and owner-spoken checks. Subject
aboutness remains independent of utterance authorship: the owner saying "Sam is
my teammate" has an owner-spoken source and a third-party subject. Only a uniquely
grounded explicit first-person assertion can become an owner fact; model labels
and the owner's presence alone cannot establish this. Unresolved aboutness stays
unknown rather than dropping the source.

Daily summaries still consume generated titles, notes, tasks and events through
`conversations_to_string` by default. The renderer and daily prompt explicitly
preserve subjects and uncertainty; they do not switch to full transcripts or
repair historical incorrect notes. Synthetic fixture gates prove deterministic
contracts only, not a population role-inversion rate or real-audio acceptance.

Speaker refinement uses the same evidence record: count hints cannot merge
confident distinct identities, and desktop-channel/near-field anchors remain
explicit candidates. Live text-only introductions can suggest an existing
contact across speaker evidence modes. An explicit introduction can create a
contact when the session permits speaker creation. Voice evidence or manual
confirmation assigns the transcript label. Unknown acoustic evidence preserves the existing
identity/status; count consolidation does not require an identity claim.

`MEDIA_NOISE_MODE` classifies before paid notes, using current speaker evidence
and bounded foreground screen observations. Its serving minima persist
`content_kind=media|noise` and the existing terminal-no-derived-effects marker.
Memory/task entrypoints and daily/simple/comprehensive recaps use the same
eligibility helper. Restoring a recording protects it, reclassification clears
its exclusion, and successful reprocessing clears the terminal marker. Shadow
preserves transcripts, labels and derived output; it never writes media edges.
Required-memory normalization consults this same persisted media policy even
when `SPEAKER_EVIDENCE_MODE` is off. Automatic sources read at most four
conversation documents, reusing each document within the admission call;
explicit user assertions retain their separate authority. The read bound counts
distinct readable source documents, so repeated evidence for one source reads
it once. Stored keep/restore and `has_photos` markers, inline photos and user
titles outrank an older
media label at every derived gate. Current manual owner anchors use P2's scoped
roles and the existing owner-duration floor; ambiguous/unscoped manual owner
anchors abstain from media exclusion without granting owner attribution. These
read-time protections never rewrite the stored classification.
The photo marker protects without fetching the photos subcollection; both the
classification adapter and required-memory read path honor it.
Media admission does
not confer owner attribution: the independent speaker policy still consumes
P2's shared `owner_attribution` role projection when serving. Outside serving,
bounded media-only reads use the existing 5% uid shadow sample, return the
legacy revision mapping and cannot defer normalization on a read error.
All derived wrappers now reach the shared gate in shadow. Aggregate/text-free
`media_classification`, `media_derived_admission` and `batch_media_admission`
logs expose bounded reasons and serving status; they contain no transcript,
account or speaker identifiers. Existing `omi_media_noise_shadow_total`
consumer/classification counters remain the parity/error surface.

Batch `projection.build_incoming` uses the same narrow transcript admission as
legacy sync after grouping and stable ID/clock assignment. Off and shadow at
zero serving preserve the complete incoming row. Serving filters only existing
marker/credit/repetition rules; an all-filtered part takes the existing empty
projection receipt, without an empty conversation, re-transcription or a new
paid call. Original results keep the existing artifact retention policy and
measured VAD accounting is retained.
There is no language-profile rejection or music classifier. Missing/partial/
stale speaker evidence remains unknown; plausible owner speech, attended calls
and explicit keep/restore protections still precede media suppression.

P3 ships observationally: `MEDIA_NOISE_MODE=shadow`,
`MEDIA_NOISE_MODE_SERVE_PERCENT=0`, digest cohort empty (the existing defaults).
Only the rollout lead may expand after protected synthetic/authorized fixture
review and a full 24-hour shadow window where available by Oct 29 12:00Z.
With consumer parity green, understood reason/error rates and no validated
false suppression, target 5% by Oct 30 12:00Z, 25% after six clean hours, and
100% by Oct 31 12:00Z. Insufficient evidence blocks expansion and requires a
renewed dated promise. Any false owner promotion or lost good speech/task
stops the ramp; rollback is percent 0 plus empty digests in shadow, or mode
off to stop observations too. Arbitrary music hallucination and instrument-only
or Android media without reliable evidence remain lead-owned follow-ups;
this gate does not repair historical derived output.
On clients with the existing Show discarded/restore capability (currently
iOS/Android), both media and noise minima are hidden from the default feed.
Bystander classification uses noise. Explicit keep/restore overrides automatic
hiding and reprocessing clears the derived-effect suppression marker. Other
clients need a visible restore surface before enabling equivalent hiding; a
wire decoder accepting `discarded` alone is not that product capability.

Cross-device reconciliation runs at completed-conversation finalization. Wall
time proposes candidates; ordered shared speech must confirm every group pair.
Grouping preserves original transcripts and audio, and a secondary with any
unique speech remains visible. Exact secondary capture keys acquire only
already-committed frame aliases to the elected primary. Coverage queries
transactionally revalidate fingerprints, privacy state, membership and primary;
edits, separation or primary replacement invalidate old aliases. No wall-time
position is converted into a source-frame receipt.

`coverage.committed_events` can construct confirmed alias receipts, but live
secondary-socket dispatch and streaming partial-window suppression remain
unwired. Closed clients query coverage. Server SNR/confidence is optional and
not consistently persisted; absent measurements retain source/duration ranking.
This branch does not repair historical derived effects or release audio based
on inferred alignment.
The remaining generalized streaming/quality-assembly work is scoped in
[streaming cross-device design](../cross_device_streaming_design.md).

Database-writing shadow paths use `refactor_modes.shadow_sampled`: capture
coverage, speaker evidence and boundary evidence each declare
`<FLAG>_SHADOW_PERCENT`, default 5. Serve cohorts always write; zero disables
shadow writes. No serve percentage or digest cohort is configured in source.


Wave 2 call projection preserves optional `meeting_link`,
`call_controls_detected` and `call_platform` through the boundary payload.
Phone transports, matching calendar meeting links and explicit joined controls
can establish call metadata; media playback and an open chat window cannot.
Conversation locations remain owner locations, with remote participants explicit.

V4's boundary publication is serve-only under `CALLS_RECAP_MODE`; shadow
projects phone/calendar evidence locally and never adds it to the wave-1
boundary authority for non-cohort users. The per-user Soniox context terms
(`STT_VOCAB_MODE`) and the V4 action-item rules (`ACTION_ITEMS_V2_MODE`) were
retired on 2026-12-01 without ever serving: Soniox sessions carry no context
terms, and the legacy extraction rules and owner guards decide every task.

Scheduled recaps retain the completed-day grace period. An explicit on-demand
request bypasses that grace to summarize the partial day, while keeping locks,
compute admission, content guards and durable state handling.

V4's completed-local-day recap producer shares `status` and `generated_at` with
M's read adapter. Pending, failed, empty and not-generated rows keep a null
`generated_at`; only a legacy successful row without that field uses creation
time as a compatibility fallback. Stored media/noise-only days are not-generated,
not empty capture days. Rollback resumes unfinished stubs under the same ID.
Both one-shot and agentic notes mounts receive cohort-gated owner-involved task
rules, authenticated identity and matching cache identity. Exact-reference stale
capture policy still lacks its producer binding/CAS lifecycle adapter; no fuzzy
or historical task cancellation is performed.
