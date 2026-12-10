# folders: the folders API unit

Nine routes of `backend/routers/folders.py`: list (creating the system folders on first
use), create, get, update, delete, reorder, a folder's conversations, move one conversation,
move many. Design, races and departures: `docs/ports/folders/DESIGN.md`. Oracle state:
`docs/ports/folders/ORACLE.md`.

| File | Holds |
| --- | --- |
| `types.go` | `Call`, the domain types (aliases of `rules` types), the refusals a port returns |
| `ports.go` | `Folders`, `Membership`, `Views`, `Ports` |
| `handlers.go` | `Service`: one method per route, each a rule or port call per step |
| `wire.go` | wire structs, encoding, the 422 body |
| `routes.go` | the nine routes with their decode and encode |
| `reasons.go` | the closed reason set and the status and detail of each refusal |
| `rules/` | pure decisions; see its README |

The unit does no I/O. `internal/adapters/folderstore` fills `Folders` and `Membership`;
`Views` belongs to the conversations unit and is not ported
(`docs/ports/folders/requests/conversation-views.md`).

`Call`, `Input`, `Output`, `Route`, `Reason` and `ResponseError` are stand-ins for the
`apix` types, each marked `CLEANUP-NOTE`; `unit.go` and the two registration files are added
with the switch (`docs/ports/folders/requests/apix-and-registration.md`).

## Rules and the test for each

| Rule | Test |
| --- | --- |
| The routes are Python's methods and patterns, and every body is bounded | `TestRoutesAreThePythonRoutesAndEveryBodyIsBounded` |
| Every reason is declared once | `TestReasonsAreDeclaredOnce` |
| Listing runs the explicit ensure-defaults step only when no folder document is listed, and an empty result is `[]` | `TestListCreatesTheDefaultsOnlyWhenNothingIsListed` |
| Every refusal has Python's status and detail and a declared reason | `TestEveryRefusalIsServedWithPythonsStatusAndDetail` |
| An error the unit does not know reaches the shell unchanged | `TestAnErrorTheUnitDoesNotKnowIsReturnedUnchangedForTheShell` |
| A folder is encoded as the Python wire model, timestamps included | `TestAFolderIsEncodedAsThePythonWireModel` |
| A refused request shape is 422 with its location and type, before any port is called | `TestARefusedRequestShapeIs422WithItsLocationAndType` |
| Delete answers 204 with no body; reorder, bulk move and move answer Python's bodies | `TestMutationsAnswerWithPythonsBodies` |
| A move renders the conversation before it writes and again after; an unservable conversation is refused with nothing written | `TestMoveRendersBeforeItWritesAndAgainAfter` |
| A folder's conversations need only the folder to exist | `TestAFoldersConversationsNeedOnlyTheFolderToExist` |

The same routes are driven over the real adapter on the emulator in
`internal/adapters/folderstore/routes_test.go`.
