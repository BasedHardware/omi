# Support chat identity (mobile app)

- `IntercomManager` serializes native identity using AuthService session generations and its session-owned profile.
- UI entries open the messenger through `openSupportMessenger()` in `app/lib/utils/support_chat.dart`.
- Regressions: `app/test/unit/intercom_update_user_test.dart` (account switches, sign-out, failures, missing profile and anonymous sessions).
- Provider delivery requires an isolated test workspace.
- Never log out an anonymous native user: Intercom orphans its conversations on logout and merges them into the account on the next identified login. `IntercomManager` asks the SDK (`isUserLoggedIn`, `fetchLoggedInUserAttributes`: no `user_id` or `email` means anonymous) before any logout it is not sure targets an identified user, and reuses an anonymous user the SDK kept from an earlier launch.

## Signed login (server)

- Intercom enforces Messenger Security for phone apps from 2027-02-22: a login without a valid signed token becomes an unidentified user.
- `POST /v1/users/support-chat-token` (`backend/routers/support_chat.py`) signs HS256 `user_id`, `exp` (1 h) and the account's email, when verified, for the caller only.
- The key is `INTERCOM_MESSENGER_SECRET_KEY`. **Not provisioned yet:** it is not in `backend/deploy/runtime_env/`, because a revision that names a missing Secret Manager secret does not start. Without it the route answers 404, the same as a server without the route.
- To provision: in Intercom, create one Messenger secret key enabled for both iOS and Android (each app is verified with a key enabled for it); store it as a Secret Manager secret of the same name; grant the backend runtime account access; then add it under `secrets:` of the `backend` Cloud Run service in the overlay of that environment and recompose.
