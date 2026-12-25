# LEP1 audio with optional VAD coverage

The Python receiver continues processing PCM when a LEP1 VAD block covers only part of the frame grid, lies outside the frame grid, or is absent. Once edge scoring is active, uncovered windows break the consecutive speech run. Shadow comparison counts extra and uncovered scores as mismatches.

The [LEP1 wire contract](../../../../backend-go/docs/contracts/listen-edge-v1.md#validation-order) governs batch decoding. Dark rollout is limited to the internal test allowlist at 0% external traffic.
