# supportchat

`POST /v1/users/support-chat-token` signs the HS256 JWT that Intercom's Messenger Security uses to
identify the signed-in person. Python serves it (`backend/routers/support_chat.py`); this unit is
the same route for `apid` and is in no deployment selection yet.

`INTERCOM_MESSENGER_SECRET` is the workspace's messenger secret. `cmd/apid` reads it at start.
While it is unset the route answers 404 and the app opens chat without a token.

| Rule | Test |
| --- | --- |
| The token names only the caller, expires in an hour and never reaches the log | `TestTokenIsSignedForTheCaller` |
| A missing or blank secret is a 404 | `TestWithoutASecretTheTokenIsUnavailable` |
| No token without a signed-in caller | `TestAnUnauthenticatedCallerIsRefused` |
| The policy is Python's | `TestPolicyMatchesPython` |
| Status, body and token bytes are Python's | `TestSupportChat` in `cmd/apidreplay` |
