# Retained recordings stay out of automatic processing

[Protected record custody](../batch-pipeline.md#protected-record-custody) checks marker presence before discovery and in both admission transactions. A retained refusal during submission leaves the existing claim in place.

Pushd stops the affected conversation when a token operation sees the marker. It skips pending audio, projection debt, acknowledgments and release retries. Other conversations on the socket can continue. The check uses the existing transaction and cannot recall audio committed before detection.

[PR #29332](https://github.com/BasedHardware/omi/pull/29332) adds synthetic coverage in `test_go_native_record.py` and `custody_retention_test.go`. Routing defaults and recovery eligibility stay unchanged.
