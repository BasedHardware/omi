# Usage quota store

Serves `GET /v1/users/me/usage-quota` as Python's `get_chat_quota_snapshot(provision=False)` does.

| Contract | Tests |
|---|---|
| Status, body and Firestore reads match Python for every recorded case (`testdata/quota.json`, from `scripts/parity/usage_quota_oracle.py`) | `TestQuotaParity` |
| BYOK key headers refused (503, counted, no read); unauthenticated 401; deleting account 403 | `TestQuotaGates` |
| Plan rows match `backend/config/plan_catalog.json` | `TestCatalogMatchesPython` |
