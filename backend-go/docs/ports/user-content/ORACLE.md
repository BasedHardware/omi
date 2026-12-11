# Slice A oracle

The Python baseline is `backend/routers/users.py` and the document and Redis readers linked in DESIGN.md, from the Python tree in the pinned lane base. The initial cases are synthetic recorder inputs. Their Python responses, state deltas and operation counts must be captured by the Captain after unit registration.

- Analytics cases cover the retired memory endorsement write, a missing rating, and an owner message rating.
- Heartbeat cases cover a retry with lower running counters and an existing timezone.
- Recap cases cover list, folded search, detail, sharing, and a private recap with a stale share index.
- Profile cases cover a missing profile and a one-field patch.
- People cases cover list, detail, name reuse and rename.

Live routing stays on Python. Before a cutover, resolve the integrations in requests/, record the cases with Python, and replay them through parityd. The public share test fixes the expected result after stale Redis state independently of the Python recorder.
