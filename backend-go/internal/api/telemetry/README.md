# telemetry: six small ingestion surfaces

One API unit, 22 routes: client telemetry (batches, home rows, aggregates and three cron
operations), fleet telemetry, mobile feedback, CSAT, the email unsubscribe link, and
announcements. The package decodes, calls the pure rules in [`rules/`](rules) and the ports in
[`ports.go`](ports.go), and encodes. It does no I/O and never sees `net/http`.

Design, Python citations, implicit state, crash and race table and the departures:
[`docs/ports/telemetry/DESIGN.md`](../../../docs/ports/telemetry/DESIGN.md). The adapter that
fills the ports: [`internal/adapters/telemetrystore`](../../adapters/telemetrystore).

## Where the truth comes from

Nothing here is a hand copy of the Python behaviour. Four generators in
[`rules/gen/`](rules/gen) run the serving Python and write what it does; the Go tests replay it.

| Generator | Runs | Writes | Replayed by |
| --- | --- | --- | --- |
| `gen_tables.py` | `config/client_telemetry.py` constants | `rules/tables_gen.go` | `TestGeneratedTablesMatchPythonSource` |
| `gen_vectors.py` | `validate_batch`, `plan_batch`, `project_query`, `validate_summary`, version and config helpers | `rules/testdata/*.json` | `TestValidateBatchMatchesThePythonContract`, `TestPlanBatchMatchesThePythonContract`, `TestProjectQueryMatchesThePythonContract`, `TestValidateFleetSummaryMatchesThePythonContract` |
| `gen_http_vectors.py` | the six FastAPI routers, offline | `testdata/http.json` | `TestHandlersAnswerAsTheFastAPIRoutersDo` |
| `gen_model_vectors.py` | the pydantic request and response models | `testdata/models.json` | the five decoder tests below |

Regenerate with `backend/.venv/bin/python backend-go/internal/api/telemetry/rules/gen/<name>.py`
from the repository root (`gen_tables.py` runs with any `python3`). No generator touches a
store or the network.

## Rules and the test for each

| Rule | Test |
| --- | --- |
| A request Python answers before touching a store gets the same status and body here (79 recorded requests: bounds, malformed bodies, every validation class of every route, the unsubscribe pages) | `TestHandlersAnswerAsTheFastAPIRoutersDo` |
| Request bodies are refused with pydantic's issue types and locations, and accepted bodies normalize to the same values | `TestFeedbackDecoderMatchesThePydanticModel`, `TestCSATDecoderMatchesThePydanticModel`, `TestDismissDecoderMatchesThePydanticModel`, `TestCreateDecoderMatchesThePydanticModel`, `TestUpdateDecoderMatchesThePydanticModel` |
| A stored announcement, well formed or hand edited, serializes as the Python response model does | `TestStoredAnnouncementsSerializeAsThePythonModel` |
| The unsubscribe token is Python's, byte for byte, and the writer opts out exactly its owner | `TestUnsubscribeTokenIsThePythonToken` |
| A token is accepted only when it is exactly the one minted for its uid; a refused token writes nothing; an empty key refuses all | `TestUnsubscribeRefusesEveryTokenThatIsNotTheMintedOne` |
| The compiled-in fleet schema and registry are Python's files | `TestFleetContractCopiesMatchPython` |
| 22 routes, each with a full policy; the gate is enforced exactly for app-user routes; a verifier only on the signed-token route | `TestEveryRouteStatesAFullPolicy` |
| The reason set is closed and shares no name with the shell's | `TestReasonsAreClosedAndNotTheShells` |
| Batch outcomes map to the contract's responses and ingest counter results; an unknown store error reaches the shell unchanged | `TestBatchOutcomesMapToTheContractResponses` |
| A batch body carrying `NaN` or `Infinity` is not JSON: `422 telemetry_invalid`, nothing reaches the store (DESIGN T9) | `TestBatchBodyWithANonJSONLiteralIsNotJSON` |
| The fleet route spends the rate slot before it reads the body, and counts each refusal once | `TestFleetSpendsTheRateSlotBeforeReadingTheBody` |
| The aggregates roster is read for exactly the actors of the rows returned (departure T3) | `TestAggregatesReadTheRosterForTheActorsOfTheRows` |
| A store fault on a list route is served empty and counted (departure T8); the maintenance notice comes first only while the rule admits the caller, it is before its stop and not dismissed | `TestPendingAnnouncementsCountAStoreFaultServedEmpty` |
| A dismissal needs an announcement or a notice id | `TestDismissNeedsAnAnnouncementOrANoticeID` |
| An update answers "missing" before "nothing to update"; create and delete outcomes | `TestAdminUpdateAnswersMissingBeforeEmpty` |
| Feedback and CSAT write outcomes; one product event, only on first creation; a failed opt-out is the neutral page | `TestFeedbackAndCSATOutcomesMapToPythonResponses` |

The family's own tests fill the ports with a recorder (`stub_test.go`); they prove decoding,
mapping and order, not storage. Storage is proven against the emulators in the adapter package.

## What the shell answers, not this unit

Authentication (including a missing or wrong admin key), the account-deletion gate, the
`memories:modify` rate limit of the feedback route, the body bound above each route's own
limit, and the deadline. Thirteen recorded Python responses belong to those and are listed in
`shellOwned` in `http_vectors_test.go`; the open shape questions they raise are in
[`docs/ports/telemetry/requests/apix-shapes.md`](../../../docs/ports/telemetry/requests/apix-shapes.md).

## Changing a rule

Change the Python first, regenerate, and let the replay tests tell you what moved. A decoder
that must differ from Python is a departure: give it a row in the DESIGN note and a test.
