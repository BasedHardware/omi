# Request: one Go plan catalog

To: `gp-00-captain` (platform). From: `gp-27-entitlements`.

The entitlements rules (`../DESIGN.md`, "Valid plan" and "Transcription allowance") read the following from `backend/config/plan_catalog.json` (Python `config/plan_catalog.py`; `utils/subscription.py:681-849`, `database/phone_call_config.py:91-98`) at Python `a09850cd62d`:

- per-plan `phone_calls_profile`
- the `transcription` and `chat` allocations (limit and unit `question` / `usd_cent`, with `{"kind": "unlimited"}` projected to nil)
- display names
- `TRIAL_FEATURES` inputs

`cmd/gatewayd/config.go:124` already holds a hand-kept copy of part of that catalog.

Ask: an `internal/platform/plancatalog` package that embeds a generated form of `plan_catalog.json` plus a drift test against the Python file, with gatewayd migrated onto it. Without it, this unit would carry a third copy of who gets what.

The package reads the catalog only. Environment overlays (`*_LIMIT_PER_MONTH`, legacy chat env names) are not part of it (D4 in `../DESIGN.md`).

Until it exists, Slice 1 uses static Go literals for the phone profiles and basic trial metadata under `internal/api/entitlements/rules` with the same drift test, and move later.
