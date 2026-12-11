# Request: a Go port of the usage-units shadow annotation

From lane gp-11. Python annotates every gateway attempt before it is stored
(`backend/database/llm_gateway_accounting.py:93-96`, `gateway_shadow` in
`backend/database/usage_units.py`): the attempt gets `usage_units_<rate_card_version>` and
the per-user-day rollup gets shadow counters. `usage_units.py` is shared with the backend's
own usage accounting and is outside this lane's paths.

Proposed, as pure rules with a vector file generated from the Python function:

```go
// GatewayShadow returns the annotation stored on an attempt under
// "usage_units_"+version, and the rollup increments.
func GatewayShadow(event map[string]any) (version string, annotation map[string]any, rollup map[string]int64)
```

Until then the Go attempt document lacks `usage_units_<version>` and the rollup lacks its
`shadow_*` counters; every other field equals Python's
(`TestEventFieldNamesAndDefaultsEqualPythons`).
