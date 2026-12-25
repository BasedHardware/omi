# Conversation write adapter

Only tests mount the [conversation mutations](../../../docs/ports/convwrite/DESIGN.md).

| Behavior | Tests |
| --- | --- |
| Admission, ownership and deletion fences | TestAdmission, TestOwnershipAndFence |
| Metadata, structured fields and visibility | TestMetadata, TestStructured, TestEqualTasksAreEditedOneAtATime, TestVisibility |
| Transcript edits and concurrent corrections | TestSpeaker, TestCorrection, TestConcurrentCorrections |
| Encrypted data and bridge behavior | TestEncryptedAndBridge |
| Calendar links, groups, deletion and starred views | TestCalendarAndGroup, TestDelete, TestStarredProjection |
