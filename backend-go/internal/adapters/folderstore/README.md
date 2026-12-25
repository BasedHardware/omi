# folderstore: the folders unit on Firestore

Implements the ports of `internal/api/folders` on `internal/platform/docstore`. Reads run in
`Store.ReadTenant`, writes in `Store.Fenced`, always for the `apix.Call`'s tenant. Each mutation is
one transaction that reads what it decides on; the decisions themselves are the pure
functions in `internal/api/folders/rules`. The tests need the Firestore emulator
(`scripts/with-firestore.sh`, which needs `firebase` and a JDK on `PATH`).

Documents: `users/{uid}/folders/{id}` (fields exactly Python's `FolderEntity`: `id`, `name`,
`description`, `color`, `icon`, `created_at`, `updated_at`, `order`, `is_default`,
`is_system`, `category_mapping`, `conversation_count`, `revision`) and, on
`users/{uid}/conversations/{id}`, only `folder_id` and `folder_user_set` are written;
`discarded`, `deleted`, `is_locked` and `recording` are read.

## Rules and the test for each

| Rule | Test |
| --- | --- |
| The three system folders are created only for an owner with no folder document, with Python's derived ids and stored shape; a second call writes nothing | `TestEnsureDefaultsCreatesTheThreeSystemFoldersWithPythonsIDs`, `TestEnsureDefaultsLeavesAnAccountWithAnyFolderDocumentAlone` |
| Concurrent callers create one set of defaults | `TestTwoCallersCreatingTheDefaultsCreateOneSet` |
| A listing is ordered by `order` then id, omits a document with no `order`, drops what the wire model refuses, and still counts it as listed; by id, a malformed folder is an error and an unordered one is served | `TestListReturnsValidFoldersInOrderAndCountsEveryListedDocument` |
| A created folder goes after the highest order and is stored with every Python field and revision 1 | `TestCreateAppendsAfterTheHighestOrderAndStoresPythonsShape` |
| The fifty-first custom folder is refused in the transaction that would write it; system folders do not count | `TestCreateIsRefusedAtFiftyCustomFolders` |
| An update writes only sent fields, `updated_at` and the next revision (one step after a stored revision, two on an old document); an empty patch writes nothing | `TestUpdateWritesOnlyWhatWasSentAndStampsTheRevision` |
| An update never creates a missing folder | `TestUpdateOfAMissingFolderIsNotFoundAndCreatesNothing` |
| A reorder gives named folders their index; one unknown id refuses the whole request, including an id deleted a moment ago | `TestReorderSetsEachFoldersIndexAndRefusesUnknownIDs`, `TestReorderOfAFolderDeletedMeanwhileIsRefused` |
| A move writes only `folder_id` and `folder_user_set`, and recounts the folder left and the folder entered in the same transaction | `TestMoveFilesTheConversationMarksTheChoiceAndRecountsBothFolders`, `TestMoveWithinOneFolderStampsItTwiceAndKeepsItsCount` |
| A count skips a conversation marked deleted and keeps one without the field, in a move and in a delete | `TestMoveRecountsWithoutDeletedConversations`, `TestDeleteRecountsWithoutDeletedConversations` |
| A null and an empty target are each stored as sent | `TestMoveOutOfEveryFolderStoresWhatWasSent` |
| A missing, deleted, recording or locked conversation, or a missing folder, refuses the move with nothing written; the conversation is checked first | `TestMoveRefusesMissingDeletedRecordingAndLockedConversationsAndMissingFolders` |
| A move and a concurrent finalization write of the same conversation both land: the user's folder wins, finalization's fields survive, and counts match membership | `TestMoveAndFinalizationWriteNeitherLosesTheOther` |
| A bulk move moves every named conversation or none, in one transaction, and returns the number of distinct conversations moved | `TestBulkMoveMovesEveryConversationOrNone`, `TestBulkMoveOfTheLargestRequestIsOneTransaction` |
| A delete re-homes members into the named folder, else an old default folder, else none, without marking them as the user's choice, and recounts the target | `TestDeleteRehomesMembersIntoTheNamedFolderAndDeletesTheFolder`, `TestDeleteWithNoTargetUsesTheDefaultFolderOrClearsTheFolder` |
| A delete is refused for a missing folder, a system folder, itself as target and a missing target, in that order | `TestDeleteIsRefusedForMissingSystemSelfAndMissingTarget` |
| A folder is deleted only by a transaction that found no member left, across pages and against a concurrent move into it | `TestDeleteOfMoreThanOnePageLeavesNoMemberBehind`, `TestDeleteAndMoveIntoTheFolderLeaveNoMemberBehind` |
| An owner with a deletion marker is refused on every read and write, and nothing changes | `TestAnOwnerBeingDeletedIsRefusedAndNothingIsWritten` |

## Known limits

- `countMembers` reads one projected document per member (see its `CLEANUP-NOTE` and
  `docs/ports/folders/requests/docstore-count-children.md`).
- A bulk move reads its conversations one RPC at a time inside the transaction.
- `UnportedViews` is a stand-in: the rendered conversation belongs to the conversations
  unit (`docs/ports/folders/requests/conversation-views.md`).
