# Offer display-only live words from a build floor

- `LIVE_WORDS_FALLBACK_MIN_BUILD` names the first app build from which every build applies the selected recording route
  to display-only words (#31189). It is `None` while newer builds without it exist, so no build is offered them yet.
- Below the floor, or when the version is not the mobile `version+build`, `ready` carries no `live_words_fallback` and
  `/v4/live-words` refuses the fallback with 1008 before its rate limit, reservation, acceptance or provider dial.
- A phone whose speech engine fails then takes the existing restore path, exactly as with
  `DISPLAY_ONLY_LIVE_WORDS_FALLBACK_ENABLED=false`: it seals its batch file and later audio uses the connected socket.
- The foreground experiment is admitted as before. A participant whose phone engine fails without the offer keeps the
  ordinary waiting line on screen instead of the vendor words, as with the switch off.
- Keep the foreground experiment off while the floor is unset or the fallback is off: its flag applies to every install
  on an account. Before enabling it, check that all participating installs receive the offer on a fresh pendant
  recording, or fix the waiting line first. Disable the experiment before rolling back the fallback.
- Rollout: set the build number in the same change that ships the app build. Rollback: `None`, or
  `DISPLAY_ONLY_LIVE_WORDS_FALLBACK_ENABLED=false`.
- Contract: [record-admission.md](../record-admission.md#mobile-local-preview-lane-kill-switch-default-on).
