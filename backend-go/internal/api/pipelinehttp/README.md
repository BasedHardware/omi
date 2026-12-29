# pipelinehttp

The unit is dark. See docs/ports/pipelinehttp/DESIGN.md for route ownership.

| Rule | Test |
|---|---|
| The complete unit mounts in the test shell and rejects wrong principals | TestMountAndIdentity |
| Verified token identity grants only its configured roles | TestAudience and TestOIDCRoleSeparation |
| Stage, task and model validation happen before effects | TestValidation |
| Every route has an emulator case | TestLiveRoutes |
| Task presence answers Python's status and body, through the shell | TestTaskPresenceParityCorpus and TestTaskPresenceRawBodies (pipelinehttpstore) |
