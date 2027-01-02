<!-- Keep this short and honest. Reviewers read the Verification section first. -->

## What changed and why

<!-- One or two sentences. Link the issue if there is one. -->

## Product invariants affected

<!-- Name locked invariant IDs this PR touches (e.g. INV-CHAT-1), or "none".
     Registry: product/invariants/ — required when changing paths listed
     on a locked invariant. -->

## How it was verified

<!-- The commands you ran and what they showed. Exercising the real user-facing
     path counts as verification; compiling or lint passing does not.
     If something could not be verified, say so explicitly. -->

## Tests

<!-- Bug fix: point to the regression test that would have caught the bug.
     Feature: point to the tests for the core path and main error path.
     No test change: explain why none was needed. -->

## UI evidence

<!-- UI changes need a tracked image reference under
     .agent-artifacts/ui-evidence/<pr-number-or-branch-slug>/.
     Filename: <NNN>-<platform>-<slug>.png; ordinals start at 001,
     platforms: mobile-android|mobile-ios|desktop-macos|desktop-windows|web,
     slug: lowercase kebab-case, at most 40 chars, describing the screen/state.
     Sibling evidence.json (JSON, 2-space indent, trailing newline):
     {"version": 1, "images": [{"file": "001-desktop-macos-chat-home.png", "platform": "desktop-macos", "description": "Chat home", "captured_by": "agent", "source": "visual-audit"}]}
     captured_by: agent|human; source: visual-audit|playwright-e2e|screencapture|manual.
     Pin the image to a commit that contains it so it renders on GitHub
     (a bare repo-relative path passes the gate but shows as a broken image):
     ![Chat home](https://raw.githubusercontent.com/BasedHardware/omi/<commit-sha>/.agent-artifacts/ui-evidence/my-branch/001-desktop-macos-chat-home.png)
     If evidence does not apply, write: UI-Evidence: none -- <reason>
     The reason is optional. Added images still require valid filenames/manifests.
     Before creating a PR: OMI_PR_BODY_FILE=/tmp/pr-body.md git push -->

## New guards (only when adding a check or ratchet)

<!-- Cite the real merged PR or incident this guard would have caught, then answer
     in one sentence: why is this not a shared primitive instead? Delete this
     section when no check or ratchet is added. -->

## Scoped cleanups (optional)

<!-- Mention any related cleanup included in this PR and how it was verified. -->
