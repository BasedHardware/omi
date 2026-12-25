# folders rules

Pure decisions of the folders unit. They import only the standard library and are called by
the handlers and, inside the write transaction, by `internal/adapters/folderstore`.

| Rule | Test |
| --- | --- |
| A stored folder is servable exactly when the Python wire model accepts it; absent optional fields take the model's defaults; every bad field is named | `TestFromStoredAcceptsWhatTheWireModelAccepts` |
| Stored flags are read with Python truthiness | `TestTruthyIsPythonTruthiness` |
| A timestamp is served in UTC with a `Z`, with microseconds only when they are not zero | `TestWireTimeIsUTCWithMicrosecondsOnlyWhenNonZero` |
| There are three system folders, none of them the default, created only when no folder is listed | `TestSystemFoldersAreThreeAndNoneIsTheDefault` |
| The limit of 50 counts only custom folders | `TestTheFolderLimitCountsOnlyCustomFolders` |
| A new folder's order is one past the highest listed integer order | `TestNextOrderIsOnePastTheHighestIntegerOrder` |
| An absent or empty colour or icon takes the create default | `TestNewFolderTakesCreateDefaultsForAbsentOrEmptyColourAndIcon` |
| An update writes only what was sent; a sent null description clears it | `TestPatchFieldsWriteOnlyWhatWasSent` |
| The first revision stamp of an old document is never 1 | `TestRevisionOfAnOldDocumentNeverReusesOne` |
| A delete is refused in a fixed order: missing, system, into itself, missing target | `TestDeleteIsRefusedInAFixedOrder` |
| Re-homed conversations go to the named folder, else the first other default, else nowhere | `TestRehomeTargetIsTheNamedFolderThenTheFirstOtherDefaultThenNowhere` |
| Unknown reorder ids are reported in request order | `TestUnknownIDsKeepRequestOrder` |
| A conversation is movable only when it exists, is not a recording, is not deleted and is not locked | `TestAConversationIsMovableOnlyWhenItExistsIsFinishedAndIsNotLocked` |
| A conversation is counted only when `discarded` is exactly false and it is not marked `deleted` | `TestAConversationIsCountedOnlyWhenDiscardedIsExactlyFalseAndNotDeleted` |
| A single move recounts the folder left and the folder entered, once per mention | `TestASingleMoveRecountsTheFolderLeftAndTheFolderEntered` |
| A bulk move recounts each affected folder once, and its bound keeps it in one commit | `TestABulkMoveRecountsEveryAffectedFolderOnce` |
| Request bodies are refused with the Python validator's location and type | `TestRequestBodiesAreRefusedLikeThePythonModels` |
| A decoded request carries exactly what was sent, including null against absent | `TestDecodedRequestsCarryWhatWasSent` |
| Paging defaults to 100 and 0 and is bounded 1 to 1000 | `TestPagingDefaultsAndBounds` |

Old-shape acceptance is narrower than the Python model's lax mode in one place: a timestamp
must be a Firestore timestamp (Python also accepts a number or ISO text). A recorded
old-shape case decides whether that needs widening.
