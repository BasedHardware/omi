# Request: let one file use SHA-1 for a hash that is not security

To: `gp-00-captain` (owner of `.golangci.yml`). From: `gp-12-edge`.

## What

`make lint` reports two `gosec` findings in this unit and they cannot be fixed in the unit:

```
internal/api/edge/hash.go:4:2:  G505: Blocklisted import crypto/sha1: weak cryptographic primitive (gosec)
internal/api/edge/hash.go:22:9: G401: Use of weak cryptographic primitive (gosec)
```

The line is the flag rollout bucket:

```go
sum := sha1.Sum([]byte(key + "." + uid))
return rules.RolloutBucket(hex.EncodeToString(sum[:])[:15])
```

It is Python's `int(sha1(f"{key}.{uid}").hexdigest()[:15], 16) / 0xFFFFFFFFFFFFFFF`
(`backend/utils/omi_flags.py:93-96`), which is PostHog's formula, kept so a flag imported at
the same percentage keeps the same accounts. The hash decides which accounts are inside a
percentage; it protects nothing. Any other hash moves every account's bucket, so a flag at
30% would turn off for some accounts that have it and on for others. Go's result is tested
against Python's on 47 vectors (`TestRolloutBucketAndMapCacheKeyMatchPython`).

## What I did not do

Suppress it (`//nolint` is not available, by design), or write SHA-1 by hand in the unit so
the linter does not see the import. The second would pass and would be worse: the same weak
primitive, less reviewed, with the rule defeated.

## What I am asking for, one of

1. A path-scoped exclusion in `.golangci.yml`, next to the existing ones:

```yaml
      # PostHog-compatible rollout bucketing, not security (docs/ports/edge/requests).
      - path: (^|/)internal/api/edge/hash\.go$
        text: "G401|G505"
        linters: [gosec]
```

2. Or the hash moved behind `internal/platform/crypt` (for example
   `crypt.LegacySHA1Hex(text string) string`, named so nobody reaches for it), with the
   exclusion on that one file. Other units that evaluate flags server-side will need the
   same bucket, so this may be the better home.

Until one lands, `make lint` fails on this unit with exactly those two findings.
