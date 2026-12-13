# Parked audio shows in the Home waiting row

Audio a free account sends after its monthly cloud minutes are used up is parked (`allowance_held`). On 2026-12-12 that was 1,492,862 units for 829 owners, and none of it showed in the app: the conversations exist only as hidden stubs, and the Home waiting row reads `held_audio`, which covered the sync cap-hold ledger only. An owner who dismissed the limit sheet saw recordings stop turning into conversations with no explanation (Nik, 2026-12-12).

For an owner whose allowance answer is `plan_allowance_exhausted`, `GET /v1/users/me/subscription` now adds parked batch audio to `held_audio`: one recording per conversation from a bounded page of 100 units, the total scaled to the controller's `held_count`. The answer is remembered for 15 minutes and a failed read omits it. `BATCH_ALLOWANCE_HELD_SUMMARY_ENABLED=off` omits it always. A managed allowance reads nothing and shows no row.

Display only: no unit is released, admitted or billed by this change.

Code: `utils/sync/held_audio_summary.py`, `database/batch_pipeline_admission_view.py`. Tests: `test_held_audio_summary.py`.
