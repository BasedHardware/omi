# Erasure cascade

[Request](../../conversations-write/requests/erasure-runner-cascade-flag.md)

Status: open

Keep DELETE on Python until the runner reads the cascade flag. Legacy missing flags mean true. Write the flag with the tombstone and allow pending false to upgrade to true.
