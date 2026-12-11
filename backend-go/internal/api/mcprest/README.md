# MCP REST

| Contract | Test |
| --- | --- |
| Scope denial spends no limiter slot | `TestScopeAndGatePrecedeLimiter` |
| Fresh keys touch before reading goals, list or sync | `TestTouchOrderForEveryPath` |
| List and sync pagination, response projection and query refusals | `TestDraftParityFixtures`, `TestFencedReadPorts` |
| Python cursor bytes, filter fingerprints and position validation | `TestPythonListCursorVectors`, `TestCursorPositionValidation`, `TestNanoKeysetAndASCII` |
