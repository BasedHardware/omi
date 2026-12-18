# 2026-12-08: the Listen rule carries the display path

Production's URL map has routed `/v4/live-words` to the listen service since the 2026-12-04 patch, in
the same path rule as `/v3/listen`, `/v4/listen` and `/v4/web/listen`. The route reader still assumed
exactly the three capture paths, so the isolated Pusher canary-only preflight refused the shape
(`expected the three Listen paths in one exclusive rule`) and every production Pusher dispatch stopped
before registry publication (SCA-6392).

## What changed

- **Reader.** `listen_canary_routes` declares the display path (`DISPLAY_PATHS`) as a companion of the
  capture set. The capture rule is selected by identity — one rule containing all three capture paths —
  and a path inside it that is not declared still fails closed. A separate display-only rule, the state
  the module documentation anticipates, is left untouched, so display traffic stays on the incumbent
  through a stage instead of blocking the preflight.
- **Behaviour.** With the current four-path rule, a weighted Listen stage moves display connections with
  capture onto the candidate build, because one build serves both. Nothing about capture sockets, stage
  shares or the guard changes.

No client, protocol or flag behaviour changes.
