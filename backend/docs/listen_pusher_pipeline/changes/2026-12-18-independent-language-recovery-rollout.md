# Independent language recovery: approval and canary plan

Moved verbatim from [batch-pipeline.md](../batch-pipeline.md) on 2026-12-18 to keep that topic doc inside its
`pipeline-docs` byte budget (SCA-9622). The contract (key requirement, chart pin, off-by-default) stays there.

David approved the existing secret's production backend-integration binding (lead ruling ce5485), included
here; dev remains unbound. Op1 verifies the live binding and accessor permission
before deployment. Any needed IAM grant requires separate approval.

The rollout lead owns a 2026-10-26 morning review, then op1 uses an exact-ID
one-unit canary, verifies recovered words or evidenced hold and clean T1/T2/T4,
and expands the approved ten-unit prefix only after lead approval. Keep batch
admission at its approved percentage until the existing ramp gates clear;
report an unactivated path at the morning review rather than silently deferring it.
