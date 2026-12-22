# Keep late audio without restarting transcription

SCA-10286 extends [protected record custody](../batch-pipeline.md#protected-record-custody)
to Python late uploads. An accepted append still advances its upload revision
and records its receipt. A retained capture stays closed. A waiting recovery
remains waiting and a retired coordinator stays retired. Seal repair checks
again at commit.

The guard covers native and desktop record uploads. A queued job can
predate its marker. GPU admission reads the conversation
before policy and again when granting or rechecking a lease. Provider and
quarantine retries check the same target before starting work. A provider
hold keeps the outbox obligation and any prior intent. Projection checks
before publishing results or scheduling follow-ups. These checks do not
change the account privacy generation.

There is no new rollout switch. Follow the [Python drain procedure](../../runbooks/retain-closed-captures.md#python-dispatch-drain)
before any marker write. Keep migration and SCA-9808 off until their gates
are met. Synthetic regressions in `test_record_token_lease_prereview.py`,
`test_batch_admission_snapshot.py` and `test_batch_provider_stt.py` exercise
late acceptance, promotion, policy races and redelivery.
