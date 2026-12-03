# Index-journal integration harness

Runs the recorded-audio index end to end on a laptop: the **real** ledger (`LocalWalSyncImpl` with its
`WalIndexInventory`), the real save path (`_saveWalsToFile`, `_writeIndexDelta`), the real `WalIndexWorker` isolate
and the real loader in `wal_file_manager.dart`, on a real temporary directory. Nothing in the file layer is replaced.

| Part | In the harness |
| --- | --- |
| Capture | `record()` pushes a frame through `onFrameCaptured` and seals it: a real audio file, capture receipt and row. `addFile()` hands the ledger a finished file, as a pendant storage download does. |
| Server | An upload that answers with a job id, and a job status that answers `completed`. |
| Time | A variable; the ledger's periodic timers never fire by themselves, so a test decides every save. |
| Restart | Every object is dropped and built again from what is on disk. |
| Kill | `arm('crash:<point>')` ends the worker isolate at a step of a save or checkpoint; the harness then treats the process as dead: no shutdown code runs and no later worker may write. |
| Left out | Orphan-audio recovery and reclaim are switched off, so a test sees exactly what the index held. |

After every restart `boot()` checks: the loaded rows equal the rows of the last acknowledged save, field for field; no
row is duplicated; no removed row is back; loader and inventory give every row the same token; the inventory's
uploaded set is exactly the rows in status uploaded; every audio file has one row and every row its file.
`checkDisk()` adds: the files hold the ledger's rows, the worker wrote them under the ledger's tokens, and with the
experiment off no journal is left after the first save.

## Run

```bash
# The fast set (runs in CI with the rest of app/test): 6 random sequences, 4,000-row scale run.
flutter test test/harness/wal_index

# The long set:
OMI_WAL_INDEX_SEEDS=300 OMI_WAL_INDEX_FIRST_SEED=100 OMI_WAL_INDEX_SCALE_ROWS=25000 flutter test test/harness/wal_index

# Replay one failing sequence (the failure prints this line with its seed):
OMI_WAL_INDEX_FIRST_SEED=<seed> OMI_WAL_INDEX_STEPS=<steps> OMI_WAL_INDEX_SEEDS=1 flutter test test/harness/wal_index --plain-name "seeded sequences"
```

`test/fixtures/wal_index/main_632ab88db7/` holds synthetic index files written by main at that commit, by its delta
worker and by its full-snapshot writer. They are the "upgrade" input; no account data.
