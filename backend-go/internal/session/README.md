# Batch session log rules

| Rule | Test |
| --- | --- |
| A chunk key binds authenticated owner, exact capture start and audio hash. | `TestKeyScopesContentToOwnerAndCapture` |
| Select a nearby capture interval deterministically and rebuild by capture time, breaking ties by chunk key. | `TestCaptureOrder` |
| Publish at ten seconds of result quiet or sixty seconds since the first unflushed result. | `TestFlushDebounce` |
