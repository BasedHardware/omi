# Pushd producer tokens and rollback inventory

The dark C2 adapter holds one producer token per socket and conversation.
It preserves Python and reconnect tokens when clearing its own, and updates
the indexed inventory marker in the same Firestore transaction. The per-object
custody writer continues to fence each media and manifest write independently.

The hourly seal sweeper counts marked records with the same dual-label pod
inventory used by repair. Release checks the 24-hour zero window and performs
a read-only final count before retiring dual coverage. See the
[record admission runbook](../record-admission.md) for the index and operator steps.
