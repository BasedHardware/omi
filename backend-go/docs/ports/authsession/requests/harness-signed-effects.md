# Record the OAuth redirects and signed effects

To the Wave 0 harness owner. Base `f310f4d4638f`.

1. In `backend/testing/port_goldens/app.py`, send authsession requests
   with `follow_redirects=False`. The authorize route's response is the
   API's 307, including the provider consent URL in `Location`.
2. Apply the existing GitHub transport redirect pattern to the exact
   Google token, Apple token, and Identity Toolkit endpoints used by
   `backend/routers/auth.py`. Preserve path, query and request body.
   The recorder's network guard should remain active.
3. Share synthetic OAuth config and an RSA signing fixture with
   `cmd/parityd`. Initialize the Python Firebase signer with the fixture
   inside the hermetic recorder. For the Apple display-name fixture,
   route the authenticated Firebase Admin SDK update to the stub too.
   Record its path against the recorder's demo project and make both
   runtimes use the same synthetic project or a harness-level path rule.
4. For the Apple token exchange, compare the form fields and verify the
   ES256 client-secret signature against the synthetic public key before
   hashing its decoded header and claims. Both signers emit a fresh
   signature, so the raw form-body hash differs even between Python
   re-recordings. The other fields and the effect count still need exact
   comparison. The shared RSA key makes Firebase custom tokens
   deterministic.

Acceptance is a successful `make parity-record UNIT=authsession` followed
by `make parity-rerecord UNIT=authsession` with `differing=0`. The
consent fixtures must record 307 with a `location` header. The Apple,
Google and Firebase exchange fixtures must record the specified stub
effects.
