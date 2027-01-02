# CV1 recording rescue · lab only

Desktop Chrome, official Omi CV 1 3.0.21 only. No release or customer use until a healthy spare passes. If audio is irreplaceable, use wired mail-in recovery. An unexpected disconnect can skip about two seconds **per drop** in earlier observations. This is no guarantee. Late STOP or early completion can also advance the saved read position. A connected pendant may stop storing new sound, so do not use during live capture.

From this directory run `python3 -m http.server 8765 --bind 127.0.0.1`. Open `http://127.0.0.1:8765/` in desktop Chrome. Keep the tab visible, laptop awake, app closed and pendant close. Select a private, unsynced folder **outside the server directory**. Only select the assigned lab spare in Chrome. No external dependencies, analytics, audio uploads or writes to other GATT characteristics.

## What a copy contains

- The first INFO fixes the range [read, write). The optional URL fragment `#end=900000` sets an earlier exclusive sequence for repeatable bench runs. New recordings cannot extend the target.
- Each window checks INFO, requests 20,000 records, sends STOP at 900 ms or 300 records (whichever comes first), allows 250 ms to drain, then checks INFO again. Only commands 0x10, 0x11 and 0x03 are used. STOP timing is measured from before the READ write to STOP write response. Bluetooth scheduling and browser timers cannot guarantee device processing time.
- See tag `Omi_CV1_v3.0.21`, `omi/firmware/omi/src/lib/core/storage.c` (start_pending_read, consume_stop_request, sync_checkpoint_advance and storage_write). Firmware clamps READ to available records. Even a short completed READ can commit. Require at least 1,024 available at each start, over three times the early STOP threshold. With a static write pointer the last part stays on the pendant. Never reduce the margin to finish. DONE, late STOP (≥1,500 ms), code 9, missing or invalid position, or a changed read position ends the run.
- Each random output directory contains zero-padded sequence names. A .bin holds complete raw 444-byte records in wire order. The matching JSON records start, target, before/after read position, STOP milliseconds and count. Next READ starts at the first unsaved record, repeating any incomplete fragment. There are no per-fragment sequence numbers or checksums. Independent comparison matters.
- Prior windows are closed on disk before continuing. A failed window saves received bytes as .partial with an error receipt when possible. A browser crash or failed disk write can lose the current window. Keep every file. Never append a partial or infer completion from a file size. After a drop use the position-only button on the same page. No automatic resume. Unknown position (including code 9) or movement requires stopping for wired evaluation. Do not restart the copy, sync, reset, clear or update.
- Run `node --test rescue.test.mjs` on Node 22 for simulations. The following hardware gate is separate.

## Healthy-spare gate

1. Record board ID, card health evidence, official release provenance, Chrome and OS versions and commit. Use a known healthy stock spare with disposable synthetic audio only. Exclude failing media, patched builds and debugger position edits. Keep other Bluetooth clients off. With the spare disconnected, record a synthetic test tone in isolation for about 21 hours (roughly 12.5 records/s). Leave free capacity for both passes. Confirm the read and write counters survive a normal power cycle using the INFO-only check below. Reject a card with inconsistent counters or write failures.
2. Open the local URL with `#inspect`, choose a folder and connect for INFO only. Record R (read) and W (write). Require W − R ≥ 902,048 records and room before overwrite. Compute E = R + 900,000. These are integer sequences, not byte offsets. Reserve the extra synthetic tail so the full **test range** can be compared without ever requesting a short final READ.
3. Open a fresh tab with `#end=E` replacing E with its decimal value. Choose a new folder, connect, and keep the link intact until the snapshot is copied. Keep all receipts as A. Repeat with exactly the same E for B. After each pass check R again with `#inspect`. Reject any interruption, position change, missing receipt, early completion, unknown position or late STOP. Check R again after power cycling the spare.
4. Set R and E in the shell to the recorded decimal numbers. Replace A and B below with the two output directories. Run outside the served directory, using the path to verify.py. Keep both reports. Require 900,000 records, 399,600,000 bytes each, identical SHA-256, successful cmp, and unchanged R throughout. Failed verification can leave an incomplete output file. Never use it.

   ```sh
   python3 /path/to/verify.py A A.raw "$R" "$E"
   python3 /path/to/verify.py B B.raw "$R" "$E"
   cmp A.raw B.raw
   ```

5. **Last, synthetic spare only.** Start a separate copy. After several windows disconnect only this spare via the OS Bluetooth panel during an active READ (aim for 400 ms after READ, confirm in the host Bluetooth trace). Record the timing and method. Confirm a halt, prior files retained and partial bytes saved. Reconnect via the position-only button. Capture baseline, new read position and the halt message. Inspect the Bluetooth trace to ensure no READ follows the drop. An unchanged pointer or code 9 does **not** demonstrate movement detection. If unchanged, repeat in a fresh run only after confirmed unchanged INFO. If unknown, stop. Require an actual moved-pointer report before passing.
