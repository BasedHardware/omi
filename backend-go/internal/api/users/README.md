# Users settings HTTP unit

The shared shell admits each authenticated request. Only the documented profile fields are exposed.

- Route policy matches Python where a manifest row exists (`TestRoutePolicies`).
- Consent grants require disclosure (`TestGrantRequiresDisclosure`).
- Expiry is enforced at the disclosed timestamp (`TestConsentExpiresAtBoundary`).
