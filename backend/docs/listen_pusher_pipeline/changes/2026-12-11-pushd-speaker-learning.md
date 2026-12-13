## Dark opcode 105 delivery

Pushd can schedule unnamed Cloud Tasks for speaker learning. Backend-sync processes each delivery under the
existing Firestore ledger claim. The adapter also supplies the wake callback for the C4 projection committer,
so a later audio refresh can wake a request that arrived before audio was readable.
An applied-projection wake asks Cloud Tasks to redeliver when the five-job pass leaves
unattempted work pending. A terminal ledger row already reconciled from a published
profile counts as settled, so the same pass can continue processing other jobs.

The checked-in deployment stays at zero pushd replicas and zero traffic. See the
[speaker learning contract](../speakers.md#pushd-speaker-learning) for the queue approval, identity and learning readback.
