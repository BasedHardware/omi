# Batch speaker line checks

The shared [speaker decoder](../speakers.md) increments `omi_owner_recognition_line_checks_total` for each
stored original line compared with reconstructed text, before validation or commit. A split run counts
once. A missing reconstruction stays in the existing segment-missing diagnostics. There are no new reads,
stored markers or changes to matching, naming or rollout.

For each origin (`go`, `python`, `unknown`) and split group (`yes`, `no`), divide the increase for
`text_mismatch` by the increase across all three outcomes. The other outcomes are `match` and
`timing_or_placement_failure`. Equal text with invalid timing or failed word assignment belongs to the latter,
even when the existing split refusal reason combines both causes. Report missing data or empty denominators
as unavailable.

Neither decoder caller supplies a speaker-check attempt number. Rechecks contribute again, including lines
first reached on retry. This cannot measure unique lines, isolate first attempts or establish wrong-name rates.
Treat a comparison as inconclusive if unknown origin is substantial or retry mix could explain the difference.
