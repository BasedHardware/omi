package rules

import "strings"

// Release metadata keys that decide who may receive a firmware release.
const (
	keyBlocked     = "blocked"
	keyBootloader  = "required_bootloader_sha256"
	keyAllowUIDs   = "allow_uid_sha256"
	keyChannels    = "channels"
	keyRollout     = "rollout_percent"
	accountBucket  = "account:"
	channelBeta    = "beta"
	channelStore   = "store"
	channelUnknown = "unknown"
)

// AppChannel reduces the client's X-Omi-App-Channel header to beta, store or unknown. It is
// a client assertion: it selects preview audiences and unlocks nothing else.
func AppChannel(header string) string {
	value := strings.ToLower(trimPy(header))
	if value == channelBeta || value == channelStore {
		return value
	}
	return channelUnknown
}

// Caller is what is known about who asks for firmware.
type Caller struct {
	// Known is false on routes that carry no caller identity (stable, explicit version).
	Known bool
	// UIDHash is the hex SHA-256 of the verified account id, or "" when there is none.
	UIDHash string
	// Channel is the AppChannel value.
	Channel string
	// DeviceID is the hashed device serial as sent, or "".
	DeviceID string
	// Bootloader is the bootloader digest the device reported, or "".
	Bootloader string
	// Bucket is the caller's cohort, 0 to 99; HasBucket is false when the caller has neither
	// a device id nor a verified account.
	Bucket    int
	HasBucket bool
}

// RolloutIdentifier names what a partial rollout buckets: the device when it reports a
// serial, else the verified account. device ids stay first so existing cohorts never move.
func RolloutIdentifier(deviceID string, known bool, uidHash string) (string, bool) {
	if trimPy(deviceID) != "" {
		return deviceID, true
	}
	if known && uidHash != "" {
		return accountBucket + uidHash, true
	}
	return "", false
}

// Bucket maps the SHA-256 digest of a rollout identifier to a cohort from 0 to 99. Only the
// identifier is hashed, never the release, so raising a percentage keeps existing members
// and successive releases share one cohort.
func Bucket(digest [32]byte) int {
	var n uint64
	for _, b := range digest[:8] {
		n = n<<8 | uint64(b)
	}
	return int(n % 100)
}

// Eligibility says whether one release may be offered to one caller. The set is closed.
type Eligibility uint8

// The eligibility values.
const (
	Eligible Eligibility = iota + 1
	IneligibleBlocked
	IneligibleBootloader
	IneligibleAudienceMalformed
	IneligibleAudienceExcluded
	IneligibleRolloutMalformed
	IneligibleRolloutZero
	IneligibleNoIdentifier
	IneligibleOutsideCohort
)

// Eligibilities lists every Eligibility value.
func Eligibilities() []Eligibility {
	return []Eligibility{
		Eligible, IneligibleBlocked, IneligibleBootloader, IneligibleAudienceMalformed,
		IneligibleAudienceExcluded, IneligibleRolloutMalformed, IneligibleRolloutZero,
		IneligibleNoIdentifier, IneligibleOutsideCohort,
	}
}

// ReleaseEligibility decides one release for one caller. A release with no policy is
// offered to everyone; a malformed policy fails closed so a typo cannot widen a rollout.
// explicit is true for a request that names a version: it ignores the audience and the
// percentage but still honours blocked and the bootloader gate.
func ReleaseEligibility(kv KeyValues, c Caller, explicit bool) Eligibility {
	if strings.ToLower(trimPy(kv.TextOr(keyBlocked, "false"))) != "false" {
		return IneligibleBlocked
	}
	if !bootloaderEligible(kv, c.Bootloader) {
		return IneligibleBootloader
	}
	if explicit {
		return Eligible
	}
	if kv.Has(keyAllowUIDs) || kv.Has(keyChannels) {
		switch audienceMatch(kv, c) {
		case audienceMalformed:
			return IneligibleAudienceMalformed
		case audienceMatched:
			return Eligible
		case audienceUnmatched:
			if kv.Has(keyChannels) {
				return IneligibleAudienceExcluded
			}
		}
	}
	return rolloutEligibility(kv, c)
}

func rolloutEligibility(kv KeyValues, c Caller) Eligibility {
	percent, ok := rolloutPercent(kv)
	switch {
	case !ok:
		return IneligibleRolloutMalformed
	case percent == 100:
		return Eligible
	case percent == 0:
		return IneligibleRolloutZero
	case !c.HasBucket:
		return IneligibleNoIdentifier
	case c.Bucket < percent:
		return Eligible
	}
	return IneligibleOutsideCohort
}

// rolloutPercent is the release's rollout_percent (100 when absent); false when malformed.
func rolloutPercent(kv KeyValues) (int, bool) {
	raw := trimPy(kv.TextOr(keyRollout, "100"))
	if raw == "" || asciiDigits(raw) != len(raw) {
		return 0, false
	}
	raw = strings.TrimLeft(raw, "0")
	if len(raw) > 3 {
		return 0, false
	}
	percent := 0
	for i := range len(raw) {
		percent = percent*10 + int(raw[i]-'0')
	}
	return percent, percent <= 100
}

type audience uint8

const (
	audienceUnmatched audience = iota + 1
	audienceMatched
	audienceMalformed
)

// audienceMatch applies allow_uid_sha256 (hashes, because release bodies are public) and
// channels. Either key naming the caller admits them whatever the rollout percentage.
func audienceMatch(kv KeyValues, c Caller) audience {
	uids := listMatch(kv, keyAllowUIDs, func(uid string) bool { return hexLower(uid, 64) },
		func(uid string) bool { return c.Known && c.UIDHash != "" && uid == c.UIDHash })
	channels := listMatch(kv, keyChannels, func(channel string) bool { return channel == channelBeta || channel == channelStore },
		func(channel string) bool { return c.Known && channel == c.Channel })
	switch {
	case uids == audienceMalformed || channels == audienceMalformed:
		return audienceMalformed
	case uids == audienceMatched || channels == audienceMatched:
		return audienceMatched
	}
	return audienceUnmatched
}

// listMatch reads one audience key: malformed when any item is empty or not valid, matched
// when some item is the caller's, unmatched otherwise (and when the key is absent).
func listMatch(kv KeyValues, key string, valid, mine func(string) bool) audience {
	raw, ok := kv.Text(key)
	if !ok {
		return audienceUnmatched
	}
	items, ok := lowerList(raw)
	if !ok {
		return audienceMalformed
	}
	result := audienceUnmatched
	for _, item := range items {
		if !valid(item) {
			return audienceMalformed
		}
		if mine(item) {
			result = audienceMatched
		}
	}
	return result
}

// lowerList splits a comma-separated value; an empty item makes the whole list invalid.
func lowerList(raw string) ([]string, bool) {
	var values []string
	for item := range strings.SplitSeq(raw, ",") {
		item = strings.ToLower(trimPy(item))
		if item == "" {
			return nil, false
		}
		values = append(values, item)
	}
	return values, true
}

// bootloaderEligible is an opt-in compatibility gate, not proof of device identity. A
// release that names qualified bootloaders is offered only to a device that reports one of
// them; an unknown bootloader is never inferred from a version, an account or a channel.
func bootloaderEligible(kv KeyValues, reported string) bool {
	raw, ok := kv.Text(keyBootloader)
	if !ok {
		return true
	}
	match := false
	for item := range strings.SplitSeq(raw, ",") {
		item = trimPy(item)
		if !hexLower(item, 64) {
			return false
		}
		match = match || item == reported
	}
	return match && hexLower(reported, 64)
}

// BootloaderDeclarationValid refuses a body whose bootloader gate the lenient metadata
// parser would silently drop or change: it must appear once, in the only metadata block, on
// its own "key: value" line, spelled exactly, and survive extraction unchanged. A body that
// never mentions the gate is valid.
func BootloaderDeclarationValid(body string) bool {
	spread := strings.ReplaceAll(body, kvStart, kvStart+"\n")
	declarations := 0
	for _, line := range splitLinesPy(spread) {
		if declaresBootloader(strings.TrimLeftFunc(line, pySpace)) {
			declarations++
		}
	}
	if declarations == 0 {
		return true
	}
	blocks := keyValueBlocks(body)
	if len(blocks) != 1 || declarations != 1 {
		return false
	}
	guard, ok := soleGuardLine(blocks[0])
	if !ok {
		return false
	}
	key, value, _ := strings.Cut(guard, ":")
	if trimPy(key) != keyBootloader {
		return false
	}
	extracted, ok := ParseKeyValues(body).Text(keyBootloader)
	return ok && extracted == trimPy(value)
}

// soleGuardLine returns the block's single bootloader line; false when any line is not
// "identifier:" or the gate appears other than once.
func soleGuardLine(block string) (string, bool) {
	guard, count := "", 0
	for _, line := range splitLinesPy(block) {
		line = trimPy(line)
		if line == "" {
			continue
		}
		if !identifierThenColon(line) {
			return "", false
		}
		if declaresBootloader(line) {
			guard = line
			count++
		}
	}
	return guard, count == 1
}

// declaresBootloader matches required_bootloader_sha256\b at the start, ignoring case.
func declaresBootloader(line string) bool {
	rest, ok := cutPrefixFold(line, keyBootloader)
	if !ok {
		return false
	}
	next, size := firstRune(rest)
	return size == 0 || !wordRune(next)
}

// identifierThenColon matches [A-Za-z_][A-Za-z0-9_]*\s*: at the start.
func identifierThenColon(line string) bool {
	n := 0
	for n < len(line) {
		c := line[n]
		letter := (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || c == '_'
		if !letter && (n == 0 || c < '0' || c > '9') {
			break
		}
		n++
	}
	if n == 0 {
		return false
	}
	return strings.HasPrefix(strings.TrimLeftFunc(line[n:], pySpace), ":")
}
