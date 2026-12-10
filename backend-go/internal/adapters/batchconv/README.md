# Session conversation encoding

`SessionWriter` initializes a processing row or binds an overlapping owner
conversation. It applies the P-ASSIGN transcript builder and preserves live
text edits and speaker names during capture-span replacement. Publication uses
the conversation's existing data protection, a session binding and an
update-existing fence. Empty terminal sessions discard only their generated
processing placeholder.

`TestSessionPublicationCountsAndDeletionFence` verifies the Firestore write
fence and measured operations. `TestSessionLiveReplaceKeepsTextAndSpeakerEdits`
verifies replacement against an edited live row on the emulator.
