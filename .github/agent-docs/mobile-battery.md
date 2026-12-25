# Mobile battery and lag: locked and foreground work budgets

Every locked-phone battery regression found in December 2026 was too much of something countable: a
closure copied into the SQLite worker on every save (#28814, #28876: a third of locked CPU), a SHA-256
plus `jsonEncode` per coverage lookup, a `jsonEncode` per history row on the main thread, a synchronous
Documents scan at launch, and 2, 5, 10 and 15 s polls that kept running while the phone was locked.
Tests ran with about 10 recordings, while the affected phone had 6,800. Counts can be checked on any
machine; a phone and Power Profiler only confirm the final result. In front, M8's lag was the same
kind of excess: a retention sweep that compared 6,800 rows against each of 500 doomed files on the UI
isolate (91.7% of its main thread), a citation repair on every unrelated provider tick, and Offline
Sync regrouping its whole list in `build()`.

## Rules

- **The UI isolate never scans, deletes or hydrates history; persistence, indexing and grouping run in
  the data isolate and return paged immutable view models; `build()` is pure O(visible).** The UI
  isolate opens no SQLite store (`package:sqlite3` is imported only by designated worker files), and a
  root provider's proxy hook never re-notifies on an unrelated upstream tick.
- **Test per-item work at two sizes.** Anything that runs per packet, per row or per lookup gets a test
  at a small and a realistic size (10 and 6,800 recordings), and its count must stay flat.
- **No hidden work while locked.** A timer, poll or read that serves a screen stops on
  `AppLifecycleState.paused` and catches up once on resume. The live screen stays on top of the
  navigation stack while the phone is locked, so "the route is current" does not mean the user sees it.
- **Plain data to isolates.** `_sqliteIsolate`, `PersistentIsolate.request`, `compute`, `Isolate.run` and
  `offUiIsolate` take a top-level or static function and lists, maps, strings and numbers. A closure
  copies everything it captures, on every call.
- **Nothing expensive in a `@hotPath`.** Mark per-packet and per-row functions with `@hotPath`
  (`app/lib/utils/hot_path.dart`); precompute keys and hashes outside them.

## The checks

- `app/test/perf/locked_minute_budget_test.dart` runs the production capture stack
  (`CaptureReplayWorld`) with 6,800 synced and 250 pending recordings in `wal_index.sqlite`, the pendant
  at 50 packets/s, a stale Standard-batch buffer and the live conversation route open, then locks the
  app for 10 virtual minutes. It counts worker messages and bytes, SQLite transactions, UI-isolate
  directory scans and sync file calls, coverage and recording-wait hashes, row-key encodes, full passes
  over the ledger (slice builds, drain scans), preference writes, timer fires by creating site, HTTP
  requests, socket sends, analytics events and park entry time, and repeats the run at 10 recordings. A
  second test repeats it with Standard batch granted. Budgets:
  `app/test/perf/locked_minute_budget.json`.
- `app/test/perf/foreground_budget_test.dart` scripts four screens at two sizes: a Home scroll (20 and
  1,000 conversations), opening a conversation (20 and 1,000 transcript lines), Offline Sync open plus
  one page of older history, and a foreground retention sweep with live-write rows (10 and 6,800
  recordings). It counts UI-isolate file and SQLite work (zero), citation repairs per open (one; zero on
  an unrelated tick), `groupRecordingBlocks` calls per revision (one), row builds (at most twice the rows
  seen) and file-reference checks (O(rows + doomed)). Budgets: `app/test/perf/foreground_budget.json`.
- `.github/scripts/check_mobile_battery.py` (manifest check `mobile-battery-lint`) enforces these rules
  over `app/lib`: closures to isolates, UI sync file calls (pages, widgets, providers, ui,
  `services/wals`, `services/capture`), `sqlite3` imports, `proxy-hook-notify` allowances, timers not
  stopped on lock, and `@hotPath` work. Existing exceptions, each with a reason, are in
  `app/contracts/battery/lint-allowlist.json`; the list can only shrink.
- `.github/scripts/check_product_file_line_count_ratchet.py` caps a new hand-written `app/lib` file at
  500 lines; existing files keep the `Line-Count-Exception` regime.

## Updating a budget

1. Run `flutter test test/perf/locked_minute_budget_test.dart --dart-define=OMI_LOCKED_MINUTE_REPORT=/tmp/counts.json`
   or `flutter test test/perf/foreground_budget_test.dart --dart-define=OMI_FOREGROUND_REPORT=/tmp/fg.json`
   from `app/` (with a private `TMPDIR`).
2. If the extra locked work is intended, raise that line's `budget` and `measured` and say why in its
   `comment` and in the PR body. A new timer site needs its own line. Lower budgets when work goes away.
3. A zero budget (closures to workers, cold reads, directory scans, hashes, row keys, reconnects while
   locked) is a design decision: get a battery-owner review before raising it. Lines whose comment
   starts "Known debt" are pinned at the count on `main` when the test landed (a `per` line may add a
   constant `plus`); they only go down, to the target the comment names.

## Five questions before shipping mobile work

Condensed from the December 2026 power audit:

1. **How often does it run while locked?** Per packet (50/s), per row (×6,800), per timer tick, or per
   upload? Multiply before deciding it is small.
2. **Does its cost grow with history?** Prove it flat at 10 and 6,800 recordings.
3. **What crosses a boundary, and how many bytes?** Isolate messages, platform channels and preferences
   writes copy; send only the rows that changed.
4. **Does it run when nothing is visible or nothing changed?** Hidden screens, identical revisions and
   timers while paused are pure cost.
5. **Does it wake the radio outside the upload window?** Requests, reconnects, polls and retries stay
   bounded and wait for the parked upload burst.
