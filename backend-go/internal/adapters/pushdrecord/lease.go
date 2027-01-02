package pushdrecord

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"math"
	"strconv"
	"strings"
	"time"
)

// LeaseSettings carries the shared Python pusher configuration. Duration and
// epoch are Unix seconds (fractional values are supported by Python).
type LeaseSettings struct {
	Mode, Seconds, ServePercent, ServeUIDSHA256s, DeployedAt string
}

// Lease is the per-owner decision used by the socket and drain lifecycle.
type Lease struct {
	Active, Serving bool
	Seconds         float64
}

func (s LeaseSettings) forOwner(uid string) Lease {
	seconds := parseNumber(s.Seconds)
	if seconds < 1800 || seconds > 7200 {
		seconds = 3600
	}
	mode := strings.ToLower(strings.TrimSpace(s.Mode))
	result := Lease{Active: mode == "shadow" || mode == "serve", Seconds: seconds}
	if mode != "serve" || uid == "" {
		return result
	}
	uidHash := digest(uid)
	for entry := range strings.SplitSeq(s.ServeUIDSHA256s, ",") {
		if strings.EqualFold(strings.TrimSpace(entry), uidHash) {
			result.Serving = true
			return result
		}
	}
	percent := parseNumber(s.ServePercent)
	hash := sha256.Sum256([]byte("record-token-lease:" + uid))
	bucket := float64(binary.BigEndian.Uint32(hash[:4])) / (1 << 32) * 100
	result.Serving = percent <= 100 && bucket < percent
	return result
}

func digest(value string) string {
	sum := sha256.Sum256([]byte(value))
	return hex.EncodeToString(sum[:])
}

func parseNumber(text string) float64 {
	value, err := strconv.ParseFloat(strings.TrimSpace(text), 64)
	if err != nil || math.IsNaN(value) || math.IsInf(value, 0) {
		return 0
	}
	return value
}

func epoch(stamp time.Time) float64 {
	return float64(stamp.Unix()) + float64(stamp.Nanosecond())/1e9
}

func number(value any) float64 {
	switch value := value.(type) {
	case int64:
		return float64(value)
	case float64:
		if !math.IsNaN(value) && !math.IsInf(value, 0) {
			return value
		}
	}
	return 0
}

func timestamp(value any) float64 {
	if stamp, ok := value.(time.Time); ok {
		return max(0, epoch(stamp))
	}
	return max(0, number(value))
}

func (s Store) clocks(token row, fields row, seconds float64) (signal, expiry float64) {
	pod, identified := token["pod"].(string)
	if !identified || timestamp(token["process_started_at"]) == 0 {
		return 0, 0
	}
	_, hasSignal := token["last_signal_at"]
	_, hasExpiry := token["lease_expires_at"]
	if hasSignal || hasExpiry {
		signal, expiry = timestamp(token["last_signal_at"]), timestamp(token["lease_expires_at"])
		if signal > 0 && expiry >= signal && (pod != "" || token["signal_source"] == "custody_append") {
			return signal, expiry
		}
		return 0, 0
	}
	deployed := parseNumber(s.Leases.DeployedAt)
	if deployed > 0 && pod != "" && fields["status"] == "completed" {
		return deployed, deployed + seconds
	}
	return 0, 0
}

func lapsed(now, signal, expiry, seconds float64) bool {
	return signal > 0 && now > expiry && now-signal > seconds
}

// PodProof is one complete namespace snapshot. At precedes the LIST request.
type PodProof struct {
	At      time.Time
	Present map[string]bool
}

// Fresh reports whether a nonempty snapshot is still valid for recovery.
func (p PodProof) Fresh(now time.Time) bool {
	return len(p.Present) > 0 && !p.At.After(now) && now.Sub(p.At) < 15*time.Second
}

func (p PodProof) stopped(f row, now time.Time) bool {
	if !p.Fresh(now) {
		return false
	}
	nested := ledgerField[row](f, "listen_batch_producer")
	if f["listen_batch_producer"] != nil && nested == nil {
		return false
	}
	if !p.inactive(f) || !p.inactive(nested) {
		return false
	}
	tokens, err := uploadSessions(f)
	if err != nil {
		return false
	}
	if len(tokens) == 0 {
		// Streaming producers have no upload token. Require their own identity.
		if f["record_audio_closed"] == true && f["status"] == "completed" && f["pod"] == nil && nested["pod"] == nil {
			return true
		}
		// A batch producer clears its token only after its audio is stored, so a
		// registered recording with no token left is drained (seal_record_audio).
		if f["record_lane_owner"] == "batch_live_v1" && number(f[revisionField]) > 0 && f["pod"] == nil && nested["pod"] == nil {
			return p.signalsExpired(f) && p.signalsExpired(nested)
		}
		tokens = row{"stream": f}
		if nested["pod"] != nil {
			tokens["stream"] = nested
		}
	}
	for _, v := range tokens {
		t, ok := v.(row)
		if !ok || !p.absentProducer(t) || !p.signalsExpired(f) || !p.signalsExpired(t) {
			return false
		}
	}
	return true
}

func (p PodProof) inactive(m row) bool {
	if name, ok := m["pod"].(string); ok && p.Present[name] {
		return false
	}
	return signalsBefore(m, epoch(p.At)-300, "lease_expires_at", "deadline_at", "last_heartbeat_at", "heartbeat_at", "last_signal_at")
}

func (p PodProof) absentProducer(t row) bool {
	if t["producer_engine"] != nil && t["producer_engine"] != "pushd" && t["producer_engine"] != "pusher" {
		return false
	}
	pod := ledgerField[string](t, "pod")
	started := timestamp(t["process_started_at"])
	return pod != "" && !p.Present[pod] && started > 0 && started < epoch(p.At)
}

func (p PodProof) signalsExpired(m row) bool {
	return signalsBefore(m, epoch(p.At)-300, "last_signal_at", "heartbeat_at", "last_heartbeat_at", "server_batch_audio_end") &&
		signalsBefore(m, epoch(p.At), "lease_expires_at")
}

func signalsBefore(m row, before float64, keys ...string) bool {
	for _, key := range keys {
		if raw := m[key]; raw != nil && (timestamp(raw) <= 0 || timestamp(raw) >= before) {
			return false
		}
	}
	return true
}
