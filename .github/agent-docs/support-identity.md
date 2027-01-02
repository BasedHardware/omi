# Support chat identity (mobile app)

- `IntercomManager` serializes native identity using AuthService session generations and its session-owned profile.
- UI entries open the messenger through `openSupportMessenger()` in `app/lib/utils/support_chat.dart`.
- Regressions: `app/test/unit/intercom_update_user_test.dart` (account switches, sign-out, failures, missing profile and anonymous sessions).
- Provider delivery requires an isolated test workspace.
- Never log out an anonymous native user: Intercom orphans its conversations on logout and merges them into the account on the next identified login. `IntercomManager` asks the SDK (`isUserLoggedIn`, `fetchLoggedInUserAttributes`: no `user_id` or `email` means anonymous) before any logout it is not sure targets an identified user, and reuses an anonymous user the SDK kept from an earlier launch.
- Messenger Security: `IntercomManager` asks `POST /v1/users/support-chat-token` for a signed token before login and renews it. The server signs with `INTERCOM_MESSENGER_SECRET` and answers 404 without it. Any failure logs in without a token, so chat always opens. Regressions: `app/test/unit/intercom_signed_login_test.dart`, `backend/tests/unit/test_support_chat_token.py`.
