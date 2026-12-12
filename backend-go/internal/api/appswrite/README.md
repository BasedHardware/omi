# Apps write

This isolated unit is unmounted. See [the design](../../../docs/ports/apps-write/DESIGN.md)
for the route inventory, storage contract and D5 dependencies.

| Rule | Tests |
| --- | --- |
| Authenticated mutation policies and validation | `TestPolicies`, `TestValidation` |
| Membership, count exemptions and hidden-app uninstall | `TestInstall`, `TestAccessAndDisableAfterPrivate`, `TestInstallGuards` |
| Review math and atomic updates | `TestRating`, `TestReviews`, `TestConcurrentReviews` |
| Owner checks, protected fields and key revocation | `TestOwnerAndKeys` |
| Redaction, approval and cache eviction | `TestProjection`, `TestCatalogInvalidation` |
| Multipart creation, clone defaults and external ports | `TestCreateAndPersona`, `TestD5` |
