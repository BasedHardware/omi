# GCS objects

Frame writes use create-only JPEG uploads and compare bytes on retry. Screenshots use owner/conversation paths. V4 GET signing uses the caller's signer and clock, with host as the only signed header.

`TestProfileListing` follows page tokens across empty pages. `TestIAMFramePair` checks IAM signing and expiry. `TestObjects` covers the contract, cancellation and size limits. No binary registers this adapter.
