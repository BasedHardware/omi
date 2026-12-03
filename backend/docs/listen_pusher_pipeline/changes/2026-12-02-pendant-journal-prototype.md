# Pendant journal v1, unmounted server prototype

No application role mounts these routes. There is no server enrollment switch, released client change, background scan or phone release response in this patch. The two adapters run against the same data path in the emulator tests.

A mono 16 kHz Opus leaf covers at most 50 frame ordinals in one 3,000-frame page. Its digest covers codec, device key, epoch, first ordinal, packet lengths, sample counts and exact bytes. The authenticated principal scopes the page separately. A sparse offer names each leaf. A gap stays missing even if both neighbors match.

The test server registers an object intent before sending encrypted bytes to the storage writer. A Firestore transaction adds missing leaves and their processing obligation together. A competing socket and upload can both send the bytes. Only previously missing positions produce work. A worker can reclaim the obligation and reconstruct those original packets using a pinned generation. A changed epoch, conflict or revocation leaves the phone responsible for its copy. The independent local ring proof is unchanged.

**Stored is nonterminal.** It can avoid a second transfer while the phone retains the original. It cannot authorize retirement, ring advancement, conversation publication, or usage charging. End can precede the bytes. Disconnect records no End.

**Before serving**, the production adapters need account/entitlement and epoch enrollment authorities, a bounded worker wake and repair path, source cuts from actual processing, a backing-vector promotion transaction, a durable deletion-intent owner, complete purge wiring, source-based publication and usage deduplication. A global recordings deletion can precede assignment of a staged pack to any conversation. Its scope over those originals needs an explicit product decision. Do not release an original based on a shared pack, a local advisory lock, a completed transcript, an expired lease or a cached grant. Recheck sibling isolation and late conditional writes against the intended bucket settings before enrollment. Training requires its own authorization.

The archive and backing tests use synthetic packets with the local storage adapter. It models create-only uploads but cannot qualify GCS retention or version semantics. The Firestore tests require a dedicated loopback emulator and a demo project. The test's injected checks do not establish production auth, billing or serving compatibility. See `tests/integration/test_pendant_journal_intake_emulator.py` and `tests/unit/test_pendant_journal_*.py`.
