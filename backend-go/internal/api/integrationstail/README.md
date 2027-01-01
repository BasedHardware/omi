# integrationstail

Dark HTTP unit for calendar mutations, Google reads, imports, messaging and X. See [design](../../../docs/ports/integrationstail/DESIGN.md) for the route audit and port contracts.

`TestRouteDifference` mounts the exact audited route set. The store package runs HTTP tests through the same shell, including `TestValidation` and `TestBoundaries` for rejected input.

The separately registered `x-account` unit selects only the authorization URL
and disconnect. It requires full mode, Firestore and Redis. URL generation
checks `X_OAUTH_CLIENT_ID`, `X_OAUTH_CLIENT_SECRET` and `X_OAUTH_REDIRECT_URI`.
An explicit empty `X_OAUTH_SCOPES` differs from leaving it unset. The X replay
checks the URL against the PKCE verifier in Redis and checks both the connection
and sync registry on disconnect. Use the [task replay procedure](../taskintegrations/README.md)
with `unit=x-account` and `-run TestXAccountPython`.
