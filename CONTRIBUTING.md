[English](CONTRIBUTING.md) | [اردو](CONTRIBUTING.ur.md)

# Contributing to Omi

## Choose your path

**OSS Extension Surface** covers apps, plugins, SDKs, firmware, client UI and docs.
Run the public CI checks from the repository root with
`python3 .github/scripts/run_checks.py --lane ci --base origin/main --head HEAD`.
Include a reproduction or a focused test. No private tools, rollout flags or
internal receipts are required. Existing hardware and UI review gates still apply.

**Maintainer-Run Core Interior** covers `backend/utils/batch_pipeline/`,
`backend-go/` and production deploy overlays. Open an issue first and agree on
one maintainer to own the contract, rollout and rollback. Keep changes to that
contract in one PR. See [AGENTS.md](AGENTS.md) and the
[contribution guide](https://docs.omi.me/doc/developer/Contribution).

## What we want most

Bug reports with reproductions and logs, apps and integrations built on the
platform, and community ports (Windows/Linux clients, new device integrations).
Core PRs are welcome under the quality bar in the guide. Contributors who land
significant work get the Discord Contributor role; the team occasionally sends
hardware or credits to standout contributors.

## Bounties

Only the Omi team posts bounties, on GitHub issues labeled "Paid Bounty 💰".
Each bounty states a written proof spec (measurable target, how it is verified,
real-hardware demo where relevant) and names the maintainer who judges it.
The race is open. The first PR that meets the spec wins, and tasks are never
locked. Payment happens only after the work ships in a release; claim by
emailing [team@basedhardware.com](mailto:team@basedhardware.com) with the
bounty link. Full rules: [Bounties](https://docs.omi.me/doc/contribute/bounties).

## Conduct and contacts

This project follows the [Contributor Covenant Code of Conduct](CODE_OF_CONDUCT.md);
enforcement contact is [team@basedhardware.com](mailto:team@basedhardware.com).
User support: [help.omi.me](https://help.omi.me) / [help@omi.me](mailto:help@omi.me).
Business, legal, licensing, and bounty claims: [team@basedhardware.com](mailto:team@basedhardware.com).
