# 2026-12-06: a fresh row the newest-commits read missed waits for the paced stock scan

Follows [the projection stock discovery pace](2026-12-01-projection-stock-discovery-pacing.md), which stated the
wait for a row *older* than the newest-commits window. A row committed *inside* that window can take the same
path. The newest-commits read samples a random half page inside the window on every pass
(`ProjectionDiscovery.recent_page`), so a pass can start after the row's commit; when every pass of the row's
window does, the row is carried by the paced stock scan instead: up to one window, then the stock reads that
reach it.

Observation only. The sampling, the pace and every counter are unchanged. The whole-chain emulator suite caught
it on 2026-12-06: a row of an account without a wake waited 32.1 s for its text against the suite's 26 s bound
in [run 47698270448 attempt 1](https://github.com/BasedHardware/omi/actions/runs/47698270448/job/146236150914);
attempt 2 of the same commit passed with 18.4 s. The suite's bound now states this path (one newest-commits
window, the stock reads the plan's pages can require, two passes), and the delivery budgets of the arms and the
scenarios carry the same term so a row on that path can still be observed.

Who acts on it: nobody at rollout time. Compare the guard in the 2026-12-01 note over a window long enough to
include the tail, and read `omi_batch_pipeline_sweep_writes_total{read="main"|"finish"}` for a share that grows
past the pace's own allowance before treating a tail as a regression.
