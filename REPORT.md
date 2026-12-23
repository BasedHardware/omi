# Unit test run: PR 29776, split 1 of 3 (`NR%3==1`)

Read-only run. This report is the only file changed.

## Result

**One failure is new on the PR.** Every other failure also happens on main.

| Cause | Tests | Files | Alone on PR | On main |
|---|---:|---:|---|---|
| New on the PR: terminal-writer owner allowlist | 1 | 1 | fails | this test case does not exist on main; the whole file passes there |
| Depends on test order: `wave.Error` | 1 | 1 | passes | passes alone, fails in the same chunk |
| Stubbed `database.redis_db` lacks `bounded_redis` | 7 | 1 | fails | fails |
| This machine: `helm` not installed | 151 | 11 | fails | fails |
| This machine: shallow clone lacks two old commits | 36 | 2 | fails | fails |

The 187 "this machine" failures all pass, on both the PR and main, once `helm` and the two commits are present (see Extra check).

## What was run

- Commit tested: `412150fc03812b709cc18814e3fb989363aa0426`, the head of PR 29776 when fetched. The PR has since moved to `0a1a07441d2da70097d63461571423d8c6743b72`, which was **not** tested.
- Baseline: main at `ac7afeef33e1ae3152449c16ee188846b7e6b7c7` in a separate worktree. This is also the PR's merge base. Both have the same dependency lock file and used the same virtualenv.
- Command, from `backend/`: `BACKEND_PYTEST_WORKERS=4 BACKEND_UNIT_TEST_FILE_LIST=/tmp/split.txt bash test.sh` (4 cores, Python 3.11.15). It took 697 s and exited 1.
- Files: **1,174 run, 0 not run**, out of 3,521 unit test files. The runner put 1,093 files in 55 chunks and ran 81 in their own process. No timeouts or crashed workers.

| Full run | Tests |
|---|---:|
| Passed | 34,045 |
| Failed | 196 (130 failed, 66 setup errors) |
| Skipped | 122 |
| Deselected | 36 |

16 files had at least one failing test.

## Not run or limited

- **Not run at all: 56 skipped tests** on this machine: 36 need a Firestore emulator, 1 needs a local Redis, 5 need `promtool`, 4 need `kubectl`, and 10 skip by design (`registered dispatch covers integration and sync only`). No emulator, `promtool` or `kubectl` was set up.
- The other 66 of the 122 skips ran and passed on the PR when their files were rerun alone with `helm` present. They were not run on main.
- 36 tests were deselected by the runner's default marker filter (`not integration and not slow`) and were not run.
- `helm` was not installed and the clone was shallow, so 187 tests could not do their real checks in the full run. They were checked separately, below.
- On main, only the 16 failing files were run, plus the one full chunk needed for the order-dependent test.

- The repository's pre-push check, run on the whole PR against main, failed `product-file-line-count-ratchet` and `product-invariants`. Both concern the PR's own files. This report was pushed with the check's base set to the tested PR commit, where it passed.

## Failures that are not caused by this machine

1. `test_lifecycle_state_table_writers.py::test_terminal_status_writers_match_strict_owner_allowlist[database/go_conversation_purge.py]`: new on the PR. The PR changes `backend/database/go_conversation_purge.py`, and the test reports `delete_document.commit` as a terminal writer that is not in its allowlist.
2. `test_go_record_wal.py::test_live_alias_needs_exact_completed_native_seal[finish]`: passes alone on both commits. It fails in chunk 24 on both, and failed again when chunk 24 was repeated on the PR. The traceback shows `wave.open` is still a mock when this test runs, so another test in the chunk probably leaves it patched. Which one was not traced.
3. `test_lazy_conversation_processing.py` (7 tests): the fixture replaces `database.redis_db` with an empty stub, and importing `utils.subscription` then needs `bounded_redis` from it. Same on main.

## Extra check

The 13 files that failed because of this machine were rerun one at a time with `helm` v3.18.4 on `PATH` and commits `a1cfd2683b38` and `0a435947a971` fetched. All 13 passed on the PR and on main, with no failures or errors. The CI workflow installs its own Helm; its version was not compared.

## Every failing test

(a) full run, (b) alone on the PR, (c) on main at `ac7afeef33e1`, file run alone unless noted. All paths are under `backend/tests/unit/`. "Setup" marks an error in a fixture, not in the test body.

### `test_lifecycle_state_table_writers.py` (1)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `test_terminal_status_writers_match_strict_owner_allowlist[database/go_conversation_purge.py]` | `AssertionError: TERMINAL-WRITER-OWNER (conversation): intended owner utils/conversations/lifecycle.py + database/conversations.py:claim_conversation_status_in_txn; new writers=[('database/go_conversation_purge.py', 'delete_document.commit')]; stale allowlist entries=[]. Route new terminal writes through the owner; remove retired exceptions explicitly.` | fails | fails | no such test case |

### `test_go_record_wal.py` (1)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `test_live_alias_needs_exact_completed_native_seal[finish]` | `wave.Error` | fails | passes | passes alone; fails in same chunk |

### `test_lazy_conversation_processing.py` (7)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `TestShouldDeferDesktopProcessing::test_architect_is_not_deferred` | Setup: `ImportError: cannot import name 'bounded_redis' from 'database.redis_db' (unknown location)` | fails | fails | fails |
| `TestShouldDeferDesktopProcessing::test_basic_plan_is_deferred` | Setup: `ImportError: cannot import name 'bounded_redis' from 'database.redis_db' (unknown location)` | fails | fails | fails |
| `TestShouldDeferDesktopProcessing::test_byok_basic_with_openai_is_not_deferred` | Setup: `ImportError: cannot import name 'bounded_redis' from 'database.redis_db' (unknown location)` | fails | fails | fails |
| `TestShouldDeferDesktopProcessing::test_byok_basic_without_openai_is_deferred` | Setup: `ImportError: cannot import name 'bounded_redis' from 'database.redis_db' (unknown location)` | fails | fails | fails |
| `TestShouldDeferDesktopProcessing::test_lookup_error_fails_safe_to_not_deferred` | Setup: `ImportError: cannot import name 'bounded_redis' from 'database.redis_db' (unknown location)` | fails | fails | fails |
| `TestShouldDeferDesktopProcessing::test_neo_unlimited_is_deferred` | Setup: `ImportError: cannot import name 'bounded_redis' from 'database.redis_db' (unknown location)` | fails | fails | fails |
| `TestShouldDeferDesktopProcessing::test_operator_is_not_deferred` | Setup: `ImportError: cannot import name 'bounded_redis' from 'database.redis_db' (unknown location)` | fails | fails | fails |

### `test_capture_window_resolution_r3.py` (14)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `test_continuous_sync_v2_edges_no_worse_than_base[1.0005-extents5-sync]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', '0a435947a9:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_continuous_sync_v2_edges_no_worse_than_base[1.0005-extents5-v2]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', '0a435947a9:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_continuous_sync_v2_edges_no_worse_than_base[1.0005-extents6-sync]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', '0a435947a9:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_continuous_sync_v2_edges_no_worse_than_base[1.0005-extents6-v2]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', '0a435947a9:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_continuous_sync_v2_edges_no_worse_than_base[1.2-extents0-sync]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', '0a435947a9:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_continuous_sync_v2_edges_no_worse_than_base[1.2-extents0-v2]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', '0a435947a9:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_continuous_sync_v2_edges_no_worse_than_base[1.2-extents1-sync]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', '0a435947a9:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_continuous_sync_v2_edges_no_worse_than_base[1.2-extents1-v2]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', '0a435947a9:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_continuous_sync_v2_edges_no_worse_than_base[1.2-extents2-sync]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', '0a435947a9:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_continuous_sync_v2_edges_no_worse_than_base[1.2-extents2-v2]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', '0a435947a9:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_continuous_sync_v2_edges_no_worse_than_base[1.2-extents3-sync]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', '0a435947a9:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_continuous_sync_v2_edges_no_worse_than_base[1.2-extents3-v2]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', '0a435947a9:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_continuous_sync_v2_edges_no_worse_than_base[1.2-extents4-sync]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', '0a435947a9:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_continuous_sync_v2_edges_no_worse_than_base[1.2-extents4-v2]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', '0a435947a9:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |

### `test_diarizer_batch_prereqs.py` (4)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `test_batch_can_pin_a_published_digest_and_rejects_malformed_digest` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_batch_pod_fits_the_n1_standard_4_pool_and_surges_on_rollout` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_batch_scheduling_and_resources_are_disjoint_from_embedding` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_hpa_metric_has_scrape_resource_labels_and_busiest_pod_adapter_mapping` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |

### `test_gpu_fleet_retirement.py` (14)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `test_bare_chart_defaults_cannot_restore_gpu_capacity[parakeet]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_cpu_language_id_release_remains_independent_and_scalable` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_maintenance_zero_preserves_every_object_and_model[diarizer]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_maintenance_zero_preserves_every_object_and_model[vad]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_parakeet_guard_retirement_is_scoped_and_batch_keeps_own_replicas[False]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_parakeet_guard_retirement_is_scoped_and_batch_keeps_own_replicas[True]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_prod_hosted_vad_is_retired_to_zero_and_keeps_its_rollback_objects` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_prod_streaming_retirement_wins_over_warm_replica_and_autoscaler_settings[parakeet-extra0]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_prod_streaming_retirement_wins_over_warm_replica_and_autoscaler_settings[parakeet-extra1]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_production_callers_cannot_resolve_retired_endpoints[backend-listen]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_production_callers_cannot_resolve_retired_endpoints[chart:backend-listen]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_production_callers_cannot_resolve_retired_endpoints[chart:pusher]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_production_callers_cannot_resolve_retired_endpoints[pusher]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_retired_guard_cannot_write_hpa_or_render_a_floor_even_with_stale_schedule` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |

### `test_internal_gateway_helm.py` (26)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `test_batch_bootstrap_keeps_old_service_selectors_until_warm_floor_is_ready` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_batch_drain_overlay_detaches_warm_fallback_before_deletion` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_batch_drain_overlay_preserves_the_live_fallback_pod_template` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_batch_has_an_isolated_route_and_preserves_900_second_timeout[dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_batch_has_an_isolated_route_and_preserves_900_second_timeout[prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_batch_hpa_qualification_overlay_uses_only_the_external_max_metric` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_batch_shared_overlay_routes_both_services_to_ready_fallback` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_batch_warm_fallback_rolls_with_primary_image_in_the_same_release[aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_batch_warm_fallback_rolls_with_primary_image_in_the_same_release[bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_default_service_charts_do_not_require_gateway_crds[diarizer]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_default_service_charts_do_not_require_gateway_crds[nllb-translation]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_default_service_charts_do_not_require_gateway_crds[parakeet]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_default_service_charts_do_not_require_gateway_crds[vad]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_gateway_requires_reserved_address` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_rollback_prepare_preserves_live_fallback_pool_and_new_fallback_is_on_demand` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_routes_policies_and_separate_services_preserve_all_old_resources[diarizer-dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_routes_policies_and_separate_services_preserve_all_old_resources[diarizer-prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_routes_policies_and_separate_services_preserve_all_old_resources[nllb-translation-dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_routes_policies_and_separate_services_preserve_all_old_resources[nllb-translation-prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_routes_policies_and_separate_services_preserve_all_old_resources[parakeet-dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_routes_policies_and_separate_services_preserve_all_old_resources[parakeet-prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_routes_policies_and_separate_services_preserve_all_old_resources[vad-dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_routes_policies_and_separate_services_preserve_all_old_resources[vad-prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_shared_gateway_uses_named_internal_address_and_namespace_listener[dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_shared_gateway_uses_named_internal_address_and_namespace_listener[prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_spot_drain_and_steady_overlays_preserve_the_17_plus_1_cap` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |

### `test_listen_workload_identity_chart.py` (20)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `test_prod_listen_renders_workload_identity_without_json_key_env[listen-dg-canary]` | Setup: `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_listen_renders_workload_identity_without_json_key_env[listen-parakeet]` | Setup: `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_listen_renders_workload_identity_without_json_key_env[listen-soniox]` | Setup: `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_listen_renders_workload_identity_without_json_key_env[listen-velma-canary]` | Setup: `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_listen_renders_workload_identity_without_json_key_env[prod-omi-backend-listen]` | Setup: `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_private_secret_env_cannot_carry_a_key_credential[GOOGLE_APPLICATION_CREDENTIALS]` | `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_private_secret_env_cannot_carry_a_key_credential[SERVICE_ACCOUNT_JSON]` | `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_private_secret_env_cannot_shadow_chart_or_dispatch_owned_env[GOOGLE_CLOUD_PROJECT]` | `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_private_secret_env_cannot_shadow_chart_or_dispatch_owned_env[OMI_LLM_GATEWAY_FEATURE_MODE]` | `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_private_secret_env_cannot_shadow_chart_or_dispatch_owned_env[STT_SERVICE_MODELS]` | `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_private_secret_env_renders_references_only` | `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_refuses_the_retired_private_env_overlay` | Setup: `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_rejects_key_overrides_and_dev_behavior_is_preserved[credential_override_render0]` | Setup: `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_rejects_key_overrides_and_dev_behavior_is_preserved[credential_override_render1]` | Setup: `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_rejects_key_overrides_and_dev_behavior_is_preserved[credential_override_render2]` | Setup: `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_rejects_key_overrides_and_dev_behavior_is_preserved[credential_override_render3]` | Setup: `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_rejects_key_overrides_and_dev_behavior_is_preserved[credential_override_render4]` | Setup: `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_rejects_key_overrides_and_dev_behavior_is_preserved[credential_override_render5]` | Setup: `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_rejects_key_overrides_and_dev_behavior_is_preserved[credential_override_render6]` | Setup: `AssertionError: helm is required to verify the listen render` | fails | fails | fails |
| `test_prod_rejects_key_overrides_and_dev_behavior_is_preserved[credential_override_render7]` | Setup: `AssertionError: helm is required to verify the listen render` | fails | fails | fails |

### `test_messaging_maintenance_chart.py` (6)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `test_cronjob_renders_as_sole_owner` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_default_renders_nothing_and_cloud_scheduler_owns_the_job` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_refuses_two_owners_or_none[options0]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_refuses_two_owners_or_none[options1]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_refuses_two_owners_or_none[options2]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_refuses_two_owners_or_none[options3]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |

### `test_owner_identity_retry_telemetry.py` (22)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `test_actual_inventory_proof_primary_reason_and_unchanged_io[budget-read_budget]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_actual_inventory_proof_primary_reason_and_unchanged_io[count-inventory_count_mismatch]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_actual_inventory_proof_primary_reason_and_unchanged_io[coverage-decoded_coverage_hole]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_actual_inventory_proof_primary_reason_and_unchanged_io[decode-blob_decode_failed]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_actual_inventory_proof_primary_reason_and_unchanged_io[download_cap-read_budget]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_actual_inventory_proof_primary_reason_and_unchanged_io[duration-decoded_duration_mismatch]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_actual_inventory_proof_primary_reason_and_unchanged_io[generation-inventory_metadata_invalid]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_actual_inventory_proof_primary_reason_and_unchanged_io[listing-listing_limit]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_actual_inventory_proof_primary_reason_and_unchanged_io[manifest-manifest_inventory_invalid]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_actual_inventory_proof_primary_reason_and_unchanged_io[missing-blob_missing]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_actual_inventory_proof_primary_reason_and_unchanged_io[odd_pcm-blob_decode_failed]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_actual_inventory_proof_primary_reason_and_unchanged_io[overlap-decoded_overlap]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_actual_inventory_proof_primary_reason_and_unchanged_io[pair-inventory_pair_mismatch]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_actual_inventory_proof_primary_reason_and_unchanged_io[read-blob_read_failed]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_actual_inventory_proof_primary_reason_and_unchanged_io[window-no_proven_window]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_first_finalization_pipeline_emits_funnel_without_counting_reprocess` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_literal_baseline_and_instrumented_outputs_and_cache_bytes_identical[disabled]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_literal_baseline_and_instrumented_outputs_and_cache_bytes_identical[failed_embedding]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_literal_baseline_and_instrumented_outputs_and_cache_bytes_identical[partial]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_literal_baseline_and_instrumented_outputs_and_cache_bytes_identical[resolved]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_literal_baseline_and_instrumented_outputs_and_cache_bytes_identical[spanless]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |
| `test_literal_baseline_and_instrumented_outputs_and_cache_bytes_identical[zero]` | Setup: `subprocess.CalledProcessError: Command '['git', 'show', 'a1cfd2683b38cff64522a890acb5ea8467ef0567:backend/utils/conversations/speaker_resolution.py']' returned non-zero exit status 128.` | fails | fails | fails |

### `test_parakeet_shape_canary.py` (2)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `test_chart_isolated_one_gpu_and_internal_service` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_listener_projection_is_opt_in_and_keeps_existing_volumes` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |

### `test_record_seal_sweep_budget.py` (1)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `test_rendered_job_budget_keeps_deadline_and_concurrency_guards` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |

### `test_record_seal_target_patch.py` (34)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `test_any_unapproved_server_spec_change_blocks_forward_and_inverse[dry-run]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_any_unapproved_server_spec_change_blocks_forward_and_inverse[readback]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_any_unapproved_server_spec_change_blocks_forward_and_inverse[rollback]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_bad_live_target_is_refused[kind]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_bad_live_target_is_refused[name]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_bad_live_target_is_refused[namespace]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_bad_live_target_is_refused[uid]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_bad_live_target_is_refused[version]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_cli_private_packet_before_apply_and_verified_rollback` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_conflicting_or_unapproved_partition_defaults_are_refused[apiVersion-v2]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_conflicting_or_unapproved_partition_defaults_are_refused[defaultMode-384]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_conflicting_or_unapproved_partition_defaults_are_refused[extra-True]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_incompatible_live_owned_fields_are_rejected_before_packet[affinity]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_incompatible_live_owned_fields_are_rejected_before_packet[args]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_incompatible_live_owned_fields_are_rejected_before_packet[backoff]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_incompatible_live_owned_fields_are_rejected_before_packet[command]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_incompatible_live_owned_fields_are_rejected_before_packet[cpu]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_incompatible_live_owned_fields_are_rejected_before_packet[deadline]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_incompatible_live_owned_fields_are_rejected_before_packet[fresh_off]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_incompatible_live_owned_fields_are_rejected_before_packet[hostname]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_incompatible_live_owned_fields_are_rejected_before_packet[image]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_incompatible_live_owned_fields_are_rejected_before_packet[memory]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_incompatible_live_owned_fields_are_rejected_before_packet[mount]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_incompatible_live_owned_fields_are_rejected_before_packet[per_index]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_incompatible_live_owned_fields_are_rejected_before_packet[selector]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_incompatible_live_owned_fields_are_rejected_before_packet[tolerations]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_incompatible_live_owned_fields_are_rejected_before_packet[workers]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_inverse_refuses_replaced_object_and_changed_receipt` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_packet_includes_server_volume_defaults_with_either_rendered_spelling[False-False]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_packet_includes_server_volume_defaults_with_either_rendered_spelling[False-True]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_packet_includes_server_volume_defaults_with_either_rendered_spelling[True-False]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_packet_includes_server_volume_defaults_with_either_rendered_spelling[True-True]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_target_packet_preserves_policy_and_exact_inverse_restores_entire_footprint[False]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_target_packet_preserves_policy_and_exact_inverse_restores_entire_footprint[True]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |

### `test_render_backend_runtime_env.py` (18)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `test_episode_switches_render_on_every_composition_host[dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_episode_switches_render_on_every_composition_host[prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_post_seal_switches_reach_rendered_pods_and_can_be_disabled[disabled-backend-listen-dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_post_seal_switches_reach_rendered_pods_and_can_be_disabled[disabled-backend-listen-prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_post_seal_switches_reach_rendered_pods_and_can_be_disabled[disabled-batch-pipeline-worker-dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_post_seal_switches_reach_rendered_pods_and_can_be_disabled[disabled-batch-pipeline-worker-prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_post_seal_switches_reach_rendered_pods_and_can_be_disabled[qualified-backend-listen-dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_post_seal_switches_reach_rendered_pods_and_can_be_disabled[qualified-backend-listen-prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_post_seal_switches_reach_rendered_pods_and_can_be_disabled[qualified-batch-pipeline-worker-dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_post_seal_switches_reach_rendered_pods_and_can_be_disabled[qualified-batch-pipeline-worker-prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_post_seal_switches_reach_rendered_pods_and_can_be_disabled[staged-backend-listen-dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_post_seal_switches_reach_rendered_pods_and_can_be_disabled[staged-backend-listen-prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_post_seal_switches_reach_rendered_pods_and_can_be_disabled[staged-batch-pipeline-worker-dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_post_seal_switches_reach_rendered_pods_and_can_be_disabled[staged-batch-pipeline-worker-prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_quality_push_switch_is_present_in_rendered_gke_pod[backend-listen-dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_quality_push_switch_is_present_in_rendered_gke_pod[backend-listen-prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_quality_push_switch_is_present_in_rendered_gke_pod[pusher-dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_quality_push_switch_is_present_in_rendered_gke_pod[pusher-prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |

### `test_verify_pusher_config_references.py` (24)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `test_dev_pusher_contract_requires_typesense_host_secret_clear` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_dev_pusher_literal_contracts_reject_rendered_drift[changed-BATCH_PIPELINE_PROJECTION_GHOST_SETTLE_COHORT]` | Setup: `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_dev_pusher_literal_contracts_reject_rendered_drift[changed-PROACTIVITY_V2_POSTHOG_HOST]` | Setup: `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_dev_pusher_literal_contracts_reject_rendered_drift[changed-PROACTIVITY_V2_POSTHOG_TOKEN]` | Setup: `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_dev_pusher_literal_contracts_reject_rendered_drift[missing-BATCH_PIPELINE_PROJECTION_GHOST_SETTLE_COHORT]` | Setup: `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_dev_pusher_literal_contracts_reject_rendered_drift[missing-PROACTIVITY_V2_POSTHOG_HOST]` | Setup: `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_dev_pusher_literal_contracts_reject_rendered_drift[missing-PROACTIVITY_V2_POSTHOG_TOKEN]` | Setup: `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_dev_pusher_literal_contracts_reject_rendered_drift[secret-BATCH_PIPELINE_PROJECTION_GHOST_SETTLE_COHORT]` | Setup: `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_dev_pusher_literal_contracts_reject_rendered_drift[secret-PROACTIVITY_V2_POSTHOG_HOST]` | Setup: `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_dev_pusher_literal_contracts_reject_rendered_drift[secret-PROACTIVITY_V2_POSTHOG_TOKEN]` | Setup: `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_dev_pusher_literal_policy_rejects_stale_deepgram_model` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_post_seal_controls_are_listen_only_rendered_bindings[dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_post_seal_controls_are_listen_only_rendered_bindings[prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_prod_pusher_retires_self_hosted_deepgram_without_changing_cloud_policy` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_rendered_dev_pusher_direct_bindings_match_source_contract` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_rendered_dev_pusher_google_client_id_clears_legacy_secret_source` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_rendered_dev_pusher_redis_host_clears_legacy_secret_source` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_rendered_prod_pusher_carries_only_admitted_firestore_switches` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_rendered_pusher_shared_secret_key_is_not_a_required_key[dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_rendered_pusher_shared_secret_key_is_not_a_required_key[prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_rendered_pusher_typesense_host_clears_legacy_secret_source[dev]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_rendered_pusher_typesense_host_clears_legacy_secret_source[prod]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_rendered_pusher_values_reference_configured_redis_host_key[dev-expected0]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_rendered_pusher_values_reference_configured_redis_host_key[prod-expected1]` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |

### `test_verify_pusher_promotion_evidence.py` (2)

| Test | Error line | (a) | (b) | (c) |
|---|---|---|---|---|
| `test_isolated_canary_render_uses_one_proposed_config_map_for_every_reference` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
| `test_isolated_canary_runs_as_the_workload_identity_bound_shared_ksa` | `FileNotFoundError: [Errno 2] No such file or directory: 'helm'` | fails | fails | fails |
