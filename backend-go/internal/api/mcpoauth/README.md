# MCP and OAuth HTTP boundary

`apid` registers `MetadataUnit` and `HostedReads`. The latter serves GET, HEAD
and stateless DELETE on `/v1/mcp` and `/v1/mcp/sse`, plus the API-key-only
`GET /v1/mcp/chat/wait`. Its two POST handlers support JSON-RPC and SSE for 18 scope-filtered reads,
of which routed mode sends two searches to Python.

* `get_conversations`, `get_conversation_by_id` and `get_conversations_by_ids` support
  bounded transcript pages. Detail also exposes section outlines. Multipart continuations bind the manifest and
  correction revision. Inline pages use Python’s v1 format. Go also checks an optional
  correction digest on inline pages it issued.
* `search_transcripts` scans literal speech. `search_conversations` reports keyword-only
  coverage and hydrates index candidates from the owner snapshot.
* `get_memories` merges canonical and historical pages after suppression checks.
  Both this tool and `search_memories` require an active app/key memory grant.
* `get_chat_messages` returns visible history. `get_action_items` supports list and sync pages.

* `get_deleted_conversations` emits only IDs and timestamps. `get_people` omits
  dismissed contacts, audio URLs and embeddings. `get_goals` filters inactive goals by default.
* `get_user_profile`, `get_x_posts` and `search_x_posts` require the memory grant.
  `search_action_items` and `search_x_posts` use Python’s Pinecone-off lexical ranking.
* `get_screen_activity` supports row paging and bounded app/hour/day aggregation.
  `get_daily_summaries` preserves calendar gaps and removes learned memories, counts
  and coverage without both the memory scope and persisted grant.

The full `Unit` stays unmounted. The independent `mcp-read-post` wave starts
at zero. In routed mode Go advertises all scope-visible, ungated tools.
The router sends all 11 non-native tools, unknown methods and tools,
vector-enabled searches, `search_conversations` and `search_memories` to
backend-integration before Go admission. Go's copies of those two searches sort
newest first; only Python ranks by relevance (`backend/utils/retrieval/lexical_recall.py`).
`OMI_GO_MCP_SEARCH_FORWARD=false` serves them from Go. It sends
the original request once, including every message of a mixed batch.
Read-only mode advertises and executes only the native reads. Interactive
OAuth, token issuance and trailing-slash aliases remain on Python.

| Python tools | Required before native execution |
|---|---|
| `create_memory`, `create_memories`, `edit_memory`, `delete_memory` | Live per-credential write grants, canonical write receipts, suppression and processing effects |
| `create_action_item`, `complete_action_item`, `update_action_item`, `delete_action_item` | A write-capable unit with MCP-specific validation, ownership, deletion fencing and task effects |
| `rename_person`, `dismiss_person` | Identity checks, cleanup gate and speaker state changes |
| `process_recent_conversations` | Authorized and idempotent processing dispatch |

Signed memory windows use the existing `MEMORY_V3_CURSOR_SECRET` reference.
Conversation search and transcript cursors use the existing encryption key.
Set `MCP_CURSOR_PYTHON` to the backend virtualenv interpreter to run
`TestMCPRPCPythonCursors` with the Firestore and Redis emulators. It opens Go
pages with Python’s actual codecs, reissues the positions and resumes them in Go.
This test uses synthetic credentials and no live data.

See [the design](../../../docs/ports/mcpoauth/DESIGN.md)
for the route inventory, required verifier contracts and storage bindings.

| Rule | Tests |
|---|---|
| JSON-RPC, SSE, scope and grant checks, cursor binding and owner projections | `cmd/apid.TestMCPRPC*` |
| Hosted admission, voice stream lease, post-wake scope, deletion and revocation | `cmd/apid.TestMCPHostedHTTP`, `cmd/apid.TestMCPAuthBudget` |
| Explicit effects and mountable paths | `TestRoutes`, `TestDiscovery`, `TestTransport` |
| Owner isolation, redaction and scope checks | `TestKeys`, `TestProductRoutes` |
| Provider state expires and has one winner | `TestStateRace`, `TestIntegration` |
| CSRF, PKCE, token rotation and revocation | `TestApp`, `TestToken` |
| Tools, instructions and scopes are generated from Python; read-only scopes reach every read tool; lifecycle keys are declared in every output schema | `TestRegistry`, `TestOutputSchemaGuidance`, `TestLifecycle`, `rules.TestScopeTable`, `backend/tests/unit/test_mcp_go_registry_gen.py` |

`registry_gen.json` and `rules/scopes_gen.go` are generated from
`backend/utils/mcp_server/registry.py`, `backend/utils/mcp_context.py` and
`backend/config/mcp_scopes.py`. Never edit them; change the Python source and run
`backend/.venv/bin/python backend-go/scripts/gen_mcp_registry.py`.

## Marketplace consent

The independent `app-token` unit serves POST /v1/oauth/token. It checks
the form and cookie first. The Firebase identity in the form selects the
account whose deletion marker, app access and entitlement are checked.
The 1 MiB body bound comes from the OAuth write policy. The unit uses
the configured FIRESTORE_PROJECT for verification and refuses plugin
transport overrides. The separate app-oauth unit serves the consent page.

TestAppToken in cmd/apidreplay covers both form encodings, CSRF, bad identity,
deletion, private and paid apps, setup responses and resulting Redis changes.
Only the Firebase verifier and provider network are substituted. Use the
appscatalog recording command with app-token as the unit and directory.
