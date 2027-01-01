# Request: manifest entries for the two Slice-1 routes

To: the Python route-policy owner, as a separate PR on `main`. From: `gp-35-mcp`. Status: open.

`GET /v1/mcp/goals` and `GET /v1/mcp/action-items` are listed in `backend/route_policy_legacy_missing_routes.txt:144,151` and have no manifest entry, so `apitest.CheckPolicies` has nothing to compare against. Add reviewed entries modeled on `GET /v1/mcp/conversations/deleted` (`backend/route_policy_manifest.yaml:3682`):

- `auth: {mechanisms: [mcp_api_key], placement: dependency, scopes: [goals.read]}` for goals, or `[action_items.read]` for action items
- `rate_limit: {policy_name: "mcp:read", key_subject: app_key, enforcement: fail_closed, placement: dependency}`
- `byok: not_applicable`, `timeout_class: default_method`, `surface: mcp`, `visibility: public_documented`, `data_domain: action_items`, `deprecation: {state: active}`, `owner: backend`

Remove both lines from the legacy-missing list in the same PR.
