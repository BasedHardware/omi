# Live transcript replay

The offline Soniox differential and loopback listend harness require a local
Firestore emulator, a demo project, and a current typed replay policy at
zero. Production construction leaves the handler dependency nil. The mock
receives only credential-free configuration, audio and control frames.

## Authority and limits

The preexisting-capture path refuses conversations without integer `live_producer_version=1`.
A server-generated UUID4 hex token belongs to one socket and recording.
Bind atomically installs the recording marker, `live_producer_token` on
the recording session and a 300-second recovery lease. A reconnect pins
its expected predecessor before the transaction. Only that predecessor
or the same new token can match on retry. Expiry never transfers ownership.
Each append reads both documents and checks the current token in the
same transaction. Batch producer tokens remain separate.

Unmarked Python conversations keep their previous behavior. An enrolled
Python flush reads the matching session once more. The same immutable
producer must accompany its claim, renewals and transcript processor.
No production code creates the version marker or supplies a predecessor.
Old binaries ignore this protocol. **Drain every pre-fence binary and
socket before enabling enrollment.** Keep upgraded writers in place
for enrolled rows on rollback. Never clear markers to force a takeover.

The supported row is an in-progress, enhanced, inline transcript with the
replay fixture's closed field set. The single connection has one Soniox
epoch, one contiguous acknowledged PCM16 run at 16 kHz and one plain word
per callback. The receiver keeps only the current proven tail. A restart
loses that proof. The row stores the speaker scope, encrypted segments and
the last two encrypted absorption commits. The timeline origin is immutable.
Unsupported encrypted formats, manual edits, identity inference, sync,
batch, shared, projected and recovery state fail closed. A 256 KiB
uncompressed bound keeps replay below the inline document budget.

Bind and append each read at most seven documents per attempt, including
the deletion marker, profile, generation, legal gate, conversation tombstone,
session and conversation. Bind writes at most two documents. Each new word
updates the conversation. A non-additive change also merges `home_dirty`
into the episode link and rotates the Home control generation with
`ready=false` in the same commit. Append-only changes skip both writes.
No extra Home reads. Duplicates cause no Go write or send. Neither
the session token nor a text update changes the Redis lifecycle fingerprint.

| Rule | Test |
| --- | --- |
| Only local demo stores and current zero policy | TestLiveEmulatorOnly, TestLivePolicyAndLease |
| Local route admission, unchanged fallback, ambiguous claims | TestLiveHandlerRejectsBeforeClaim, TestLiveClaimFailureBoundary |
| Delayed final words, encrypted Home receipts, keepalive, epoch and pod drain | TestLiveHandlerFinalDrain |
| Takeover, consent changes, policy rotation, provider rejection and timeout | TestLiveHandlerFencedAfterClaim |
| Native 16 kHz mobile Opus through the real handler | TestLiveHandlerOpus (libopus) |
| Unmarked conversations cannot be claimed | TestLiveLegacyDoesNotEnroll |
| Recovery lease, phase, deletion, privacy, ownership, schema and encryption fences | TestLiveTransactionFences |
| Ordered accepted audio, no recovered proof, duplicate after lost reply | TestLiveProofAndRetry |
| A lost commit acknowledgement cannot bridge another speaker | TestLiveAmbiguousCommitCannotProveBehindTail |
| Cross-owner envelope rejection | TestLiveProtectedJSON |
| Python and Go takeovers, stale writes, Redis epoch, encrypted state, Home receipts, operation counts and client frames | TestSonioxPythonDurableReplay |

Run the [Soniox test command](../../stream/listen/soniox/README.md) with
`-run 'Test(Live|Soniox)'` and include `./internal/adapters/listenlive` and
`./internal/platform/crypt`. Use only isolated emulators and synthetic keys.

## Fresh phone recordings

The loopback web and mobile path creates its own enhanced, private, in-progress
conversation and matching recording. It reserves the recording before
creating the conversation and pins its display generation, encrypted
transcript and lease. A drained web session with at most one prior segment can issue
a local handoff. A resumed writer rechecks the original binding and advances the
lease before accepting PCM. A competing lease, tombstone, lost policy or
changed consent ends replay. No client query supplies a release.

After a silent End, the next PCM can start a second generation. A new
recording and conversation receive a quiet job before the original
recording points at them. The provider and checkpoint clock span both.
Replay checks the pointer on subsequent writes. The private sync fixture
has a separate path for a single local PCM archive with paired source
coordinates. Neither archive nor rollover issues a resume handoff.

Bootstrap reads the monthly allowance and support grants. If the subscription
is absent, a fenced transaction checks again and provisions Basic before a
fresh policy read. The session orders unique vocabulary after Omi. Only
Modulate receives custom terms.

The adapter leaves quiet scheduling to the existing finalization service.
TestBrowserSession in cmd/listend exercises both stores and the queue.
TestSessionTraces checks the separate preexisting recording shape. The
rolling usage writer and production provider transports are outside this
adapter.
