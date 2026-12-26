# Renewal exclusion list

`workerd` renews staged audio that waits for its save, except for the accounts on this list. It reads the list and its
key from two secrets itself, and only while the renewal is on.

The payload is text: a JSON header with `version`, `made_at` and `entries`, one entry a line in ascending order, and the
seal in hexadecimal. An entry is the unpadded base64url form of the first 16 bytes of
`HMAC-SHA256(key, "renewal-exclusion-v1:" + uid)`. The seal is `HMAC-SHA256(key, everything before it)`. The key is 64
hexadecimal digits. The list holds no user ID, and without the key nobody can tell whether an account is on it.

| Rule | Test |
| --- | --- |
| Only the listed accounts are left out. Without a list everybody is | `TestParseNamesOnlyTheListed` |
| The publisher and this reader agree byte for byte | `TestParseReadsThePublishedVector` |
| A list that is empty, cut, changed, out of order, too short, over 72 hours old or from the future is refused as a whole | `TestParseRefusesADoubtfulList` |
| Only the latest version counts. If it can't be read, no older one takes its place | `TestSecretsReadsOnlyTheLatestVersion` |
