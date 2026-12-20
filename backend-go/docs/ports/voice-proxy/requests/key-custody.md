# Approval A for model pick

Before serving V4, obtain approval for the Go API service account to access the
existing Secret Manager key and verify that grant. This change makes no IAM changes.

| Secret (env name in Python) | Routes | Slice |
| --- | --- | --- |
| `ARTIFICIALANALYSIS_API_KEY` | V4 `/v1/auto/model-pick` | 1 |

This grant is a Slice 1 dependency: V4 takes no traffic until it lands.
Only tests exercise the no-key fallback. The other six routes need no vendor key.
