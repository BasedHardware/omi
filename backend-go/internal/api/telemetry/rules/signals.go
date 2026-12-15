package rules

import (
	"sort"
	"strconv"
	"time"
)

// SignalShardCount is SHARD_COUNT in backend/database/device_signals.py.
const SignalShardCount = 16

// SignalHour is the distinct signals one owner reported in one UTC hour of a batch.
type SignalHour struct {
	Hour    time.Time
	Signals []string // sorted
}

// HourID is the document key of an hour: its Unix seconds.
func (h SignalHour) HourID() string { return strconv.FormatInt(h.Hour.Unix(), 10) }

// Day is the UTC day of the hour.
func (h SignalHour) Day() string { return DayOf(h.Hour) }

// MembershipExpiry is when the owner's membership row for the hour may be removed.
func (h SignalHour) MembershipExpiry() time.Time { return h.Hour.Add(26 * time.Hour) }

// BucketExpiry is the expiry stamped on a new hour-shard document: nine days after the
// hour's midnight.
func (h SignalHour) BucketExpiry() time.Time {
	utc := h.Hour.UTC()
	midnight := time.Date(utc.Year(), utc.Month(), utc.Day(), 0, 0, 0, 0, time.UTC)
	return midnight.Add(9 * 24 * time.Hour)
}

// SignalHours is the grouping half of plan_hour_writes: the accepted device_signal and
// fallback observations of a batch, as distinct signals per UTC hour, oldest hour first.
func SignalHours(accepted map[string]StoredObservation) []SignalHour {
	byHour := map[int64]map[string]bool{}
	for _, observation := range accepted {
		var signals []string
		switch observation.Family {
		case "device_signal":
			signals = deviceSignals(observation.Attributes)
		case "fallback":
			signals = []string{"fallback_triggered"}
		default:
			continue
		}
		at, _, ok := ParseISO(observation.OccurredAt)
		if !ok {
			continue
		}
		hour := at.UTC().Truncate(time.Hour).Unix()
		if byHour[hour] == nil {
			byHour[hour] = map[string]bool{}
		}
		for _, signal := range signals {
			byHour[hour][signal] = true
		}
	}
	out := make([]SignalHour, 0, len(byHour))
	for hour, set := range byHour {
		out = append(out, SignalHour{Hour: time.Unix(hour, 0).UTC(), Signals: sortedKeys(set)})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Hour.Before(out[j].Hour) })
	return out
}

// deviceSignals is _signals: the event plus the filters its flags imply.
func deviceSignals(attributes map[string]any) []string {
	event := as[string](attributes["event"])
	out := []string{event}
	switch event {
	case "local_wal_stuck":
		if flag := as[bool](attributes["over_age"]); flag {
			out = append(out, "wal_backlog_age_24h")
		}
		if flag := as[bool](attributes["over_count"]); flag {
			out = append(out, "wal_backlog_over_cap")
		}
	case "capture_wedge_detected":
		reason := as[string](attributes["block_reason"])
		switch reason {
		case "count_cap":
			out = append(out, "wedge_count_cap")
		case "disk_reserve":
			out = append(out, "wedge_disk_reserve")
		case "missing":
			out = append(out, "wedge_other")
		}
	}
	return out
}

// NewSignals is the membership decision of plan_hour_writes: which of the hour's signals
// the owner had not yet reported (added), and the membership list to store. An empty added
// means nothing is written for the hour.
func NewSignals(seen, reported []string) (added, membership []string) {
	have := make(map[string]bool, len(seen)+len(reported))
	for _, signal := range seen {
		have[signal] = true
	}
	for _, signal := range reported {
		if !have[signal] {
			added = append(added, signal)
			have[signal] = true
		}
	}
	return added, sortedKeys(have)
}

// SignalShard is the hour-shard index of an owner: the first 32 bits of the owner hash.
func SignalShard(ownerHash string) int {
	if len(ownerHash) < 8 {
		return 0
	}
	prefix, err := strconv.ParseUint(ownerHash[:8], 16, 32)
	if err != nil {
		return 0
	}
	return int(prefix % SignalShardCount)
}

func sortedKeys(set map[string]bool) []string {
	out := make([]string, 0, len(set))
	for key := range set {
		out = append(out, key)
	}
	sort.Strings(out)
	return out
}
