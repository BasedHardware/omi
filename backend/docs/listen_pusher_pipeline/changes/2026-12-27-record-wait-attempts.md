# Count committed recording retries

`omi_record_wait_checks_total{reason}` counts each scheduled retry once after
commit. The reasons are `past_committed_audio`, `other_tail`, `open_barrier`,
`partial`, `recovery` and `unknown`. Any barrier refusal counts as open_barrier.
Only an explicit partial result counts as partial. Recovery counts a new
wait for the original publication. A stale scan or a dead letter adds nothing.

One job can retry many times. Use `omi_stuck_people` with
`cause="awaiting_recording"` for the existing hourly count of people.
The counter adds no stored fields, reads or writes.
