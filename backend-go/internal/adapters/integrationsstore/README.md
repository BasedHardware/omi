# Slice 1a integration reads

`Unit` exposes the 13 staged routes. Its developer authenticator checks the app key before
the HTTP shell checks the account-deletion marker. Owner queries run with a Firestore
fence. Shared views and entitlement reads come through owner ports.

| Contract | Test |
| --- | --- |
| Connection responses, calendar reads, X ordering, messaging seats and import ownership | `TestSlice1aHTTPParity` |
| Developer app key, enablement, capabilities, pagination, filters and locked previews | `TestSlice1aHTTPParity` |
| Deletion rejection, fail-closed authority, Firestore read counts and zero writes | `TestSlice1aHTTPParity` |
