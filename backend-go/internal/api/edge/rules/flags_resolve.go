package rules

import (
	"slices"
	"sort"
	"strings"
	"time"
)

const (
	mobileBatchUploadHold = "mobile-batch-upload-hold"
	receiptLongPoll       = "receipt_long_poll"
	// legacyReceiptFinishedNote is only a wire alias for released phones, never a flag of
	// its own.
	legacyReceiptFinishedNote = "receipt_finished_note"
	maxBuildDigits            = 4300

	// RedisCheckEvery is how often the snapshot asks Redis for the version hint
	// (utils/omi_flags.py:33).
	RedisCheckEvery = 15 * time.Second
	// StorePollEvery is how often the snapshot asks the store for its version whatever the
	// hint says (utils/omi_flags.py:34).
	StorePollEvery = 60 * time.Second
)

// Surface is the client surface a flags request names. The set is closed.
type Surface string

// The client surfaces.
const (
	SurfaceMacOS   Surface = "macos"
	SurfaceMobile  Surface = "mobile"
	SurfaceWebApp  Surface = "web-app"
	SurfaceWindows Surface = "windows"
)

// Surfaces lists every surface, in the order the API documents them.
func Surfaces() []Surface {
	return []Surface{SurfaceMacOS, SurfaceMobile, SurfaceWebApp, SurfaceWindows}
}

// ClientFlag is one row of the flags response.
type ClientFlag struct {
	Key string
	Resolved
}

// ResolveRequest is everything the answer to one flags request depends on.
type ResolveRequest struct {
	Now     time.Time
	UID     string
	Surface Surface
	// Platform and AppBuild are the X-App-Platform and X-App-Build headers when each was
	// sent exactly once, otherwise empty.
	Platform string
	AppBuild string
	// HoldIOSMinBuild is MOBILE_BATCH_UPLOAD_HOLD_IOS_MIN_BUILD.
	HoldIOSMinBuild string
	// Buckets holds the account's rollout position for every rule key.
	Buckets map[string]float64
}

// ResolveSurface lists the flags the store owns for a surface, in key order
// (utils/omi_flags.py:243-261). The legacy receipt alias is never listed from the store;
// on mobile it is appended as a copy of receipt_long_poll. The upload hold is disabled on
// iOS unless the build is a decimal number at least the configured minimum.
func ResolveSurface(rules []FlagRule, req ResolveRequest) []ClientFlag {
	sorted := append([]FlagRule(nil), rules...)
	sort.Slice(sorted, func(i, j int) bool { return sorted[i].Key < sorted[j].Key })
	flags := make([]ClientFlag, 0, len(sorted))
	var longPoll *Resolved
	for _, rule := range sorted {
		if !slices.Contains(rule.Surfaces, string(req.Surface)) || rule.Key == legacyReceiptFinishedNote {
			continue
		}
		resolved := Evaluate(rule, req.UID, req.Platform, req.Buckets[rule.Key])
		if rule.Key == mobileBatchUploadHold && req.Platform == "ios" && !BuildAtLeast(req.AppBuild, req.HoldIOSMinBuild) {
			resolved = Resolved{}
		}
		// Released phones have no payload expiry. Check even a cached snapshot on every request.
		if rule.Key == "local_audio_retention" && resolved.Enabled {
			if req.Surface != SurfaceMobile || !req.Now.Before(time.Date(2027, 1, 8, 0, 0, 0, 0, time.UTC)) {
				resolved = Resolved{}
			} else {
				resolved = Resolved{Enabled: true, Payload: `{"days":30,"cap_mb":10240}`}
			}
		}
		if rule.Key == receiptLongPoll {
			longPoll = &resolved
		}
		flags = append(flags, ClientFlag{Key: rule.Key, Resolved: resolved})
	}
	if req.Surface == SurfaceMobile && longPoll != nil {
		flags = append(flags, ClientFlag{Key: legacyReceiptFinishedNote, Resolved: *longPoll})
	}
	return flags
}

// BuildAtLeast reports whether build is a build number at least minimum. Both must be
// ASCII decimal digits; a missing, malformed or zero minimum admits nobody
// (utils/omi_flags.py:233-240,252-256).
func BuildAtLeast(build, minimum string) bool {
	low, okLow := buildNumber(minimum)
	have, okHave := buildNumber(build)
	if !okLow || !okHave || low == "" {
		return false
	}
	if len(have) != len(low) {
		return len(have) > len(low)
	}
	return have >= low
}

// buildNumber returns the digits without leading zeros ("" for zero).
func buildNumber(value string) (string, bool) {
	if value == "" || len(value) > maxBuildDigits {
		return "", false
	}
	for i := range len(value) {
		if value[i] < '0' || value[i] > '9' {
			return "", false
		}
	}
	return strings.TrimLeft(value, "0"), true
}

// SnapshotState says what a flags request is answered from. The set is closed.
type SnapshotState uint8

// The snapshot states.
const (
	// SnapshotLive is a snapshot the store confirmed recently enough to serve.
	SnapshotLive SnapshotState = iota + 1
	// SnapshotUnconfigured means no flag store is configured for this deployment.
	SnapshotUnconfigured
	// SnapshotUnreadable means nothing has been read from the store yet.
	SnapshotUnreadable
	// SnapshotStale means the store has not confirmed the held snapshot within the bound.
	SnapshotStale
)

// SnapshotStates lists every state.
func SnapshotStates() []SnapshotState {
	return []SnapshotState{SnapshotLive, SnapshotUnconfigured, SnapshotUnreadable, SnapshotStale}
}

// ServeSnapshot decides whether a held snapshot may be served. age is the time since the
// store last answered. A snapshot older than maxAge is refused (departure E1): the response
// is then the contract's "store unreadable" form, the same from every replica.
func ServeSnapshot(configured, loaded bool, age, maxAge time.Duration) SnapshotState {
	switch {
	case !configured:
		return SnapshotUnconfigured
	case !loaded:
		return SnapshotUnreadable
	case age > maxAge:
		return SnapshotStale
	}
	return SnapshotLive
}

// RefreshDue reports whether a request must try to refresh the snapshot
// (utils/omi_flags.py:132): either cadence has elapsed.
func RefreshDue(sinceRedis, sinceStore time.Duration) bool {
	return sinceRedis >= RedisCheckEvery || sinceStore >= StorePollEvery
}

// StoreReadDue reports whether the refresh must read the store (utils/omi_flags.py:156):
// the poll is due, or the Redis hint names a version other than the one held. hinted is
// false when Redis had no usable value; loaded is false when no snapshot is held.
func StoreReadDue(sinceStore time.Duration, hinted bool, hint int64, loaded bool, held int64) bool {
	return sinceStore >= StorePollEvery || (hinted && (!loaded || hint != held))
}

// FlagSnapshot is what the flag store adapter holds for the process: the rules of one
// store version and how long ago the store last confirmed them.
type FlagSnapshot struct {
	// Configured is false when the deployment names no flag store.
	Configured bool
	// Loaded is false until the store has been read once.
	Loaded  bool
	Version int64
	Rules   []FlagRule
	// Age is the time since the store last answered a read for this snapshot.
	Age time.Duration
}

// RedisCheckDue reports whether the refresh must ask Redis for the version hint.
func RedisCheckDue(sinceRedis time.Duration) bool { return sinceRedis >= RedisCheckEvery }
