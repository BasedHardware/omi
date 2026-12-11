# Request: registration, routing and ramp gates for the Developer API unit

To: `gp-00-captain`. From: `gp-34-developer-api`.

1. **`parity/units.json` row.** `developer-api` with `go_paths` `internal/api/developer/**`, `internal/adapters/devapistore/**` and `cmd/apid/auth_devapikey.go`. The `python_sources` are the five routers and the `backend/database/{dev,mcp}_api_key.py`, `api_key_cache.py`, `api_key_metadata.py` and `utils/{scopes,api_key_families,dev_api_keys}.py` modules. `tools/archcheck` (`main.go:153-175`) finds this DESIGN through that row only: `developerapi` does not normalize to `developer`.
2. **Authenticator registration.** In `cmd/apid/auth.go:authenticators`, add `auth[apix.AuthDevAPIKey]`, with the type in `cmd/apid/auth_devapikey.go`. Register `mountDeveloper` in `cmd/parityd` and regenerate `cmd/apid/units_gen.go`.
3. **Migration-router precedence.** Keep these on Python ahead of Go's parameterized patterns:
   - GET `/v1/dev/user/conversations/search`, ahead of GET `/{conversation_id}`.
   - POST `/v1/dev/user/conversations/from-segments`, ahead of Go's DELETE and PATCH `/{conversation_id}`, which would otherwise answer 405.
   - GET `/v1/dev/user/memories/search` and `/vector/search`.
   - POST `/v1/dev/user/{memories,memories/batch,ask,conversations}`.

   Check the effective router with one request to each.
4. **Ramp gates.** Before any K route serves, show G1, G2 and the ladder cap (`LADDER_V1_MCP_DAILY_CAPS_ENABLED`) ported behind `Fence` or off in production, using the values file. Read `RATE_LIMIT_BOOST`, `RATE_LIMIT_BOOST_EXEMPT` and `RATE_LIMIT_SHADOW_MODE` as well, because every bucket's `Max` depends on them.
5. **Departures to rule on.**
   - (a) Mint commits the key and the memory grant in one deletion-fenced batch, where Python makes two writes.
   - (b) A Go mint or revoke cannot drop Python's in-process developer-status cache (`backend/utils/dev_cache.py:32-38`), so the proactive-notification exemption can be stale for up to 300 s. The alternative is to keep Slice 2 key routes on Python until that check moves.
6. **Python subtract on `main`.** `backend/routers/developer.py:167` imports `testing.parity_pack_v0.live_capture` into a production router. It is used only at `:609,692`, on subtracted routes. Please route a `main` change that drops it, or gates the capture behind a dev-only import. Go does not port it.
