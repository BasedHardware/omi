# Omi agent guide

Read the guide for the area you are changing. `CLAUDE.md` points here.

## Routes

| Working on | Read |
|---|---|
| Backend | `backend/AGENTS.md` |
| Backend capture, Finish, conversations v3, Home | `backend/testing/pipeline_lab/README.md`; run `python -m testing.pipeline_lab affected` |
| Flutter app | `app/AGENTS.md` |
| macOS desktop | `desktop/macos/AGENTS.md` |
| Windows/Linux desktop | `desktop/windows/AGENTS.md` |
| Web app / admin | `web/app/AGENTS.md` / `web/admin/AGENTS.md` |
| Firmware | `omi/firmware/AGENTS.md` |
| CI / deployment workflows | `.github/AGENTS.md` |
| Mobile release, OTA (Shorebird) patches | `.github/agent-docs/mobile-release-process.md` |
| Public documentation | `docs/AGENTS.md` |
| Product behavior / UI | `PRODUCT.md`, `product/invariants/`; macOS UI: `desktop/macos/docs/ux-contract.md` |
| Shared client behavior | `contracts/parity/README.md` |
| Released-client compatibility | `contracts/client-compat/` |
| Spoken agent routing / adapters | `.github/agent-docs/desktop-agent-routing.md` |
| Fallbacks / fail-open paths | `.github/agent-docs/fallback-telemetry.md` |
| Plan catalog | `.github/agent-docs/plan-catalog.md` |
| App E2E | `app/e2e/SKILL.md`, `desktop/macos/e2e/SKILL.md` |
| Cursor Cloud environment | `.cursor/cloud-agent-environment.md` |
| Contributions / PR requirements | `docs/doc/developer/Contribution.mdx` |
| Failure-class classification | `product/failure-classes.md`, `scripts/failure-class` |
| Formatting | `.github/agent-docs/formatting.md` |
| Agent documentation / new checks | `.github/agent-docs/doc-maintenance.md` |

## Repository conventions

- Use a task worktree based on current `origin/main`. `make setup` installs the repository hooks, including staged-file formatting. Keep Git identity in the user's configuration; temporary test identities use `git -c`.
- Push PR branches to `BasedHardware/omi`, never the personal fork `Git-on-my-level/omi` (the `pr-head-repo` check fails those PRs); security fixes go to the private `omi-ghsa-*` advisory repos.
- This repository is public. Company metrics (revenue, churn, conversion, user or customer counts, spend) never go in code, docs, commits, PRs, issues, comments or screenshots; keep them in private notes. GitHub keeps old versions of an edited PR body.
- Upstream `main` changes land through PRs with merge commits, never squash or direct pushes. When a merge is authorized, submit the reviewed head to the merge queue with `gh pr merge <PR> --match-head-commit <SHA>`. If admission is waiting on CI, track required checks with `gh pr checks <PR> --required` and retry once eligible.
- macOS development uses dev or `omi-*` named bundles. Do not stop or replace the production Omi or Omi Beta apps; bundle details and commands live in the macOS guide.
- Migrate in-tree callers together rather than preserving retired APIs with compatibility wrappers. Released clients follow the compatibility contracts above.
- Run the component's documented verification and `make preflight`. For PR metadata, start with `scripts/pr-preflight --suggest`, then validate the draft with `scripts/pr-preflight --pr-body-file <file>`. These tools identify required invariant citations and failure-class declarations.

Keep this file a router. Add repository-specific facts at their owning guide; omit generic agent behavior and duplicated procedures. Size budgets live in `.github/scripts/check_agents_md_lean.py`.
