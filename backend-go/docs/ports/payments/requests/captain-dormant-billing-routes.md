# Request: delete or ramp two dormant billing routes

To: Conversion goal owner, through `gp-00-captain`. From: `gp-37-payments`.

Two routes are off in production. This unit will not port them:
- `GET /v2/payments/plans` (`backend/routers/storefront.py:124` at `a09850cd62d`): `STOREFRONT_LADDER_V1_ENABLED` defaults off (`backend/utils/storefront_flags.py:8`) and no deploy overlay sets it, so every call returns 404.
- `POST /v1/payments/new-owner-offer/start` (`backend/routers/new_owner_offer.py:70`): `NEW_OWNER_OFFER_ENABLED=false` in production (`backend/deploy/runtime_env/prod.overlay.yaml:1117`). Offer windows still open through `/v1/payments/paywall-decline-offer`, which this unit does port.

Ask: for each route, either delete it in Python or give it a ramp plan (cohort, metric, owner, date). Default is delete.
