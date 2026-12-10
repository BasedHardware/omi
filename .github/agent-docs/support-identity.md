# Support chat identity (mobile app)

- `IntercomManager` serializes native identity using AuthService session generations and its session-owned profile.
- UI entries open the messenger through `openSupportMessenger()` in `app/lib/utils/support_chat.dart`.
- Regressions: `app/test/unit/intercom_update_user_test.dart` (account switches, sign-out, failures, missing profile and anonymous sessions).
- Provider delivery requires an isolated test workspace.
