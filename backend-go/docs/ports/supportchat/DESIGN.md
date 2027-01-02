# Support chat token

`POST /v1/users/support-chat-token` returns `{token, user_id, expires_in}` for the signed-in caller.
The token is the HS256 JWT that Intercom's Messenger Security requires to identify a person. Python
serves the route (`backend/routers/support_chat.py`); no deployment selects this unit.

The unit has no store, provider or cache. Signing reads the clock and the secret.

## Implicit state

- **Secret.** `INTERCOM_MESSENGER_SECRET`, read once at start and trimmed. Python reads it on each
  request. Both runtimes must hold the same value before either takes this route from the other.
- **Claims.** `user_id` and `exp`, one hour ahead. Intercom would store any other claim as an
  attribute of the person. The phone asks again before the hour is over.
- **Identity.** The uid comes from authentication. The route reads no body, query or header that
  could name another account.
- **Admission.** As in Python: the deletion gate runs, user activity is recorded, there is no rate
  limit, and an invalid enrolled provider key does not refuse the request.

## Crash and race table

| Point | Outcome |
| --- | --- |
| No secret, or a blank one | 404 `support_chat_token_unavailable`. The app pauses its requests and opens chat without a token. |
| The secret is replaced in Intercom first | Tokens signed with the old one are refused. The app logs in again without a token. |
| Crash or disconnect before the response | Nothing was stored. The app asks again. |
| The account is deleted after signing | The token is valid for at most an hour and opens only the support chat. |
