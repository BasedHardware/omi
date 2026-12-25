# 2026-12-25: a phone session of a granted Plus owner stays on Python

- Go's fresh batch route (`backend-go/internal/adapters/listenbatch/fresh_policy.go`) refuses a session while Plus is the
  plan in effect, because only the Python bootstrap sends the remaining-minutes warning. It looked at the bought plan
  alone, so an owner whose Plus came from a prepaid or partner grant got no warning.
- It now applies `subscription_promo` as Python does. A refused session opens on Python as before. An owner whose Plus
  has lapsed under a live Pro grant may now be served by Go, since Python sends them no warning either.
- No flag, wire field or rollout percentage changes.
