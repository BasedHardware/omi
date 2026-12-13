# Clean up failed sync upload staging

The v2 sync upload stages each request in a fresh job directory before it can
archive retained audio or hand files to a worker. A staging error now removes
that directory before returning the existing rejection. The caller receives
staged paths only after the entire batch succeeds. Cleanup is local to the
failed request and adds no remote operations.

The regression test covers a later filename rejection and an I/O error after
a partial write. Both failures clear the failed request's directory and
preserve the bytes staged by a different request for the same account.
