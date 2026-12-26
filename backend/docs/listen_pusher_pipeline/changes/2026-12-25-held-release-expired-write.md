# 2026-12-25: a failed database write no longer ends a held-audio release

- Firestore can refuse a write with "The referenced transaction has expired or is no longer valid", or because another
  writer won. Nothing is written then. If the release worker had no hold reserved at that moment, it ended the owner's
  release as if the work were done. The audio stayed held, and nothing started the release again.
- The worker now leaves the release running and gives its lease back. The next sweep tries again.
- With a hold reserved nothing changes: the release already kept the reservation and went on.
- Every other failure still ends an unreserved release, as before. No flag.
- A release that already ended this way stays ended.
