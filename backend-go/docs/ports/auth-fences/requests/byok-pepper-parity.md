# Request: one BYOK pepper for both runtimes

To: `gp-00-captain` (release preflight) and `gp-27-entitlements`. From: `gp-33-auth-fences`. Blocks: `gp-27` Slice 3 (R10/R11 writes).

## What

Python stores `HMAC-SHA256(BYOK_FINGERPRINT_PEPPER, fp)` when the pepper is set, and `fp` as-is when it is not. It accepts either form
on read (`backend/utils/byok.py:34,38-61,286-292`). The G3 fence in Go accepts the same two forms. Once Go writes enrolments
(R10), a pepper that differs between the runtimes breaks the check in both directions. A fingerprint written by Go then matches neither
form in Python, so the user gets 403 on every Python route, and the reverse holds too.

## Ask

1. `apid` reads `BYOK_FINGERPRINT_PEPPER` through `builder.Env` (untrimmed, in `readRaw`), from the **same secret reference** Python
   uses. It is unset wherever Python's is unset. Set but empty (`""`) counts as unset in both runtimes (`byok.py:34,55`).
2. Add a release preflight that compares the reference (secret name and version, or absence) on the serving revisions of `apid` and of
   Python. It must never read the value. Its output, including whether a reference is present on any revision, is recorded only on the
   private tracker and in operator logs, never in these public docs or in a PR.
3. `gp-27` Slice 3 ships the parity case `auth-fences/DESIGN.md` §8 p2/p3 with its first write.
4. `gp-27/DESIGN.md` Slice 3 calls the pepper "an existing-key ref". Confirm it against the serving revisions before relying on that,
   and record the result where ask 2 says.
