# Python values in Go adapters

Use the decoder's types when choosing a truth test. For example, a JSON
number read with UseNumber is a json.Number, while a Firestore integer is
an int64. An empty typed slice only counts as empty in profiles that
recognize its concrete type. These are compatibility rules for the callers,
not a general implementation of Python's object model.

Run from backend-go to refresh the scalar vectors with the backend's Python
environment and to replay them in Go.

```sh
../backend/.venv/bin/python internal/platform/pyvalue/testdata/record.py
../backend/.venv/bin/python internal/adapters/integrationsstore/testdata/record.py
go test ./internal/platform/pyvalue
go test ./internal/adapters/integrationsstore -run TestConversationQueryFastAPI
```

The integration recorder takes the four query defaults and bounds from
`backend/routers/integration.py:295–315`. It exercises FastAPI parameter
validation in isolation. It does not call the list handler or authenticate.

## Where the rules apply

Paths below start in `internal/adapters/` unless prefixed with `platform/`
or `backend/`. Line numbers refer to the integration merge.

| Family | Examples | Decision |
| --- | --- | --- |
| Truth tests | `platform/pyvalue/truth.go:11–74`, `usagequotastore/usage.go:159`, `reviewstore/change_wire.go:151` | Keep the six decoded-type profiles in the table test. Quota defaults preserve the original value or substitute int64 zero as in `backend/database/user_usage.py:237–246`. Journal objects also carry key order. |
| Boolean fields | `insightstore/advice.go:269`, `integrationsstore/messaging.go:104`, `memorystore/source_fields.go:95` | Parse recognized true and false spellings separately from truth tests. For example, the nonempty string "false" parses to false. Memory also accepts native ints. |
| Whole numbers | `stagedtaskstore/candidate.go:63`, `integrationsstore/store.go:165`, `memorystore/source.go:181`, `usagequotastore/usage.go:172` | Share integral floats, booleans, int64 and integer strings. Memory also accepts native ints and zero fractional suffixes. Quota uses Python int(), which truncates floats. |
| Stored dates | `devapistore/keys.go:181`, `usercontentstore/recaps.go:404`, `insightstore/advice.go:291` | Share the four common string layouts. The developer adapter trims and converts to UTC. Advice preserves the absence of a zone. |
| Epochs and response timestamps | `chatsessionstore/pytime.go:24,80`, `integrationsstore/calendar.go:169–179`, `memorystore/source.go:227`, `insightstore/advice.go:303`, `reviewstore/change_wire.go:182` | Pydantic applies the seconds/milliseconds cutoff to the floor, then adds the absolute fractional part rounded to microseconds. In particular, -1.25 gives 1969-12-31T23:59:58.250000Z. Keep this behavior for `backend/models/chat_session.py:28` and `backend/models/advice.py:26–27`. |
| JSON floats and quoted strings | `goalstore/hash.go:30,53`, `userstore/pyjson.go:28,34`, `insightstore/graph_json.go:45–47`, `chatsessionstore/pyjson.go:122,162`, `conversations/speaker_scopes.go:244–248`, `pipelinehttpstore/presence_cache.go:32` | Share token formatting. Object order, depth limits, separators and non-finite checks belong to each format. |
| JSON fingerprints and receipt keys | `platform/transcriptparts/fingerprint.go:245`, `devapistore/cards.go:62`, `devapistore/screen_cursor.go:82`, `workstreamstore/receipts.go:47`, `workstreamstore/checkpoints.go:113`, `syncintake/record_key.go:28,69` | Normalize floats before compact encoding. The float immediately below 0.0001 uses scientific notation in `backend/database/transcript_multipart.py:389`. A logarithm can round it across the cutoff. |
| FastAPI errors | `integrationsstore/query.go:46,70`, `platform/apix/query.go:19,36`, `platform/apix/errors.go:122` | Reuse the shell parsers and include ge/le metadata on bound errors. Query integers accept 1_0. Body errors need a different location. |
| Pagination | `integrationsstore/query.go:193`, `integrationsstore/store.go:134`, `integrationsstore/search.go:81`, `insightstore/advice.go:81`, `chatsessionstore/history.go:125,138`, `memorystore/mcp_page.go:105` | List endpoints share limit and offset validation. Search clamps a page and size. Scan budgets, filtering before counting and mixed-source cursors have different stopping conditions. |
| Encrypted fields | `platform/crypt/crypt.go:120`, `reviewstore/open_loops.go:64`, `reviewstore/change_wire.go:26`, `chatsessionstore/history.go:285`, `memorystore/mcp_page.go:307` | The codec is already shared. Open loops require hex and zlib after opening the envelope (`backend/database/open_loops.py:73–79`). Journal fields use JSON with datetime markers (`backend/database/review_store.py:377–384`). Keep the decoders and failure handling separate. |
| Firestore paths and filters | `platform/docstore/docstore.go:165`, `platform/docstore/partition.go:16`, `chatreadstore/store.go:40`, `mcpoauthstore/identity.go:49`, `memorystore/review.go:25`, `pipelinehttpstore/tasks.go:200`, `telemetrystore/announcements.go:68`, `insightstore/canonical.go:96` | Use the same segment check as Doc. StorableID adds length, encoding and reserved-name checks. Equality filters preserve concrete types. |

## Known limits

* `platform/pyvalue/int.go:11` preserves the narrower stored integer
  contract. Pydantic accepts "1.0" and "1_0" as integers where
  `integrationsstore/store.go:165` rejects both, including the search
  input at `integrationsstore/search.go:81` (`backend/models/conversation.py:1212–1213`).
  Memory accepts "1.0" but rejects "1_0" (`memorystore/source.go:181`,
  `backend/models/memories.py:637`, curation_weight).
