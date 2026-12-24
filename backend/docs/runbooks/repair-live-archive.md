# Recover an orphaned live archive

Run from `backend/` on the operator Mac with Python 3.11, ADC for
`based-hardware` / `omi-uc1`, private sync bucket reads and securely injected
`ENCRYPTION_SECRET`. Record a Firestore read budget first. Use `ro-prod` for
inspection. Before writes verify quiet readers and the finalizer are serving.
Use `prod-operator` for writes, with Modulate access (`MODULATE_API_KEY`) and
local Silero VAD for apply. The ordinary v3 sweep supplies notes separately.

Keep basenames in `/Volumes/Ephemeral/scratch/capturereprocess/` (0700).
Find creates a private 0600 JSONL list of finalization job IDs, one
`{"job":"…"}` per line. A cap hit means incomplete discovery. Select and
order the approved subset privately before apply. Keep the original order
and the same ledger for every subsequent step. The ledger contains private
snapshots and recovered text. Protect it through undo and remove it under
the approved retention procedure.

```sh
.venv/bin/python -m scripts.repair_live_archive find --since 2026-12-24T00:00:00Z --max-reads 500 --list found.jsonl
.venv/bin/python -m scripts.repair_live_archive --list selected.jsonl
.venv/bin/python -m scripts.repair_live_archive apply --list selected.jsonl --limit 5
.venv/bin/python -m scripts.repair_live_archive settle --list selected.jsonl
.venv/bin/python -m scripts.repair_live_archive undo --list selected.jsonl
.venv/bin/python -m scripts.repair_live_archive undo --list selected.jsonl --execute --limit 5
```

Use zero-based `--offset` on writes, at most five per invocation. For lists
of up to ten jobs, plan shows numbered rows with reads, finished cards,
cards to release, cards waiting for another recording and cards whose claims
overlap the gap (`cards_getting_words`). That last count is an upper bound
until recognition. Audio seconds are the maximum before VAD. Uncovered
time lacks both stored audio and words.
Only encrypted live batches in the custody bucket qualify. Sync copies,
proven sync windows and existing speech are excluded. A result crossing
a removed gap is withheld. A claimed recording without a staged result
needs operator investigation. Never clear its claim. Rerun apply to resume
a staged result if versions still match.

No card means `no_card` before spending. Hidden captures need speech and
a keep verdict. Visible captures complete even on silence. Words go in
clock order and only inside a card's own claim. Covered cards keep their
notes and receive no new work. Transcription failures get a quiet finish
even without new words, unless another recording still fails. Those cards
keep their failure and any new words. Pending, discarded, locked, edited
and deleted cards are skipped individually. Account and recording fences
still stop the whole repair. Let the sweep finish before settle.
Investigate changed or unproven rows privately. Undo restores each recording
and its changed cards together only at the logged versions and digests.
It retains payment custody and cannot reverse provider spend or search indexing.
