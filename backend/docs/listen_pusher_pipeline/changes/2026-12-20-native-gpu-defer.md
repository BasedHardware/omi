# Native GPU defer accounting

The [GPU worker](../batch-pipeline.md) spends its first-check bit before sending a recheck. Workerd may refund a proven first funding refusal. If dispatch is uncertain, a native defer preserves the attempt and meters a non-BYOK grant once. Audio stays pending.

Keep rollout off pending approval for sessionstore migrations 018 and 019, in order. Keep both through binary rollback. Test the wire contract with `test_first_dispatch_evidence_consumed_before_retry_and_later_checks` and legacy accounting with `TestLegacyNativeGPUDefer`.
