# Subscription cache writer fence

Status: open.

Keep BYOK and subscription writes on Python. Go needs the same Redis
begin/end writer protocol and generation TTL, plus a cross-runtime test
covering a Python read during a Go write and after a failed Go callback.
