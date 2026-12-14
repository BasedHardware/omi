# Developer GET cutover dependencies

The unit has no runtime registration. Keep search routes on Python ahead of the
parameterized conversation detail route. The full unit cannot use MountReadOnly.

* Supply the decoded query names, including empty values, through Ports.QueryNames.
  The current apix input only looks up values by name. Unit construction rejects
  a missing provider so strict unknown-parameter checks cannot silently disappear.
* Bind the developer authenticator to Store.TouchDeveloperCredential, Redis and
  the service clock. Use FirebaseBearer for the inventory and scope endpoints.
  Supply the cutover, directory, daily cap and rate bucket ports exactly once.
* Bind canonical reads for action items, folders, conversation cards and detail,
  default-visible memories and goals. Pass the live call and context through.
  Preserve encrypted caches, missing-item caches, list deadlines and budget headers.
* Card progress counts consumed rows before filtering and excludes the probe.
  A returned cursor takes precedence over an offset. Memory lookahead stays
  inside 5,000 rows. Recaps use the configured document budget or 25,000 by default.
* Replay the corpus against the complete wiring before serving traffic. Check
  populated projections and legacy credentials with missing creation timestamps.
