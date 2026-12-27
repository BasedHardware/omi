package disclosure

import (
	"crypto/sha256"
	"encoding/hex"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// skewMargin is pre_pairing_quarantine.SKEW_MARGIN.
const skewMargin = 15 * time.Minute

// pairingAllows is media_disclosure.pairing_allows: a capture whose clock is not trusted is shown
// only when it ends up after the owner's device was paired. Quarantine stamps came later than
// some of these rows. Every other row is allowed without a read.
func (c *Cards) pairingAllows(row map[string]any) (bool, error) {
	if readmodel.Quarantined(row) {
		return false, nil
	}
	// early_recording_opened (OPENED_FIELD): Support opened exactly this recording or card for its owner.
	if row["capture_time_trust"] != "untrusted" || truthy(row["manual_end"]) || row["early_recording_opened"] == true {
		return true, nil
	}
	captured := earliest(row["started_at"], row["finished_at"])
	if captured.IsZero() {
		return false, nil
	}
	anchor, err := c.anchor(row)
	return err == nil && !captured.Before(anchor.Add(-skewMargin)), err
}

// anchor is resolve_pairing_anchor: when the capture's device was paired, else the owner's first
// pairing, else the account's creation. Python's last resort is the Firebase Auth record.
func (c *Cards) anchor(row map[string]any) (time.Time, error) {
	if c.user == nil {
		user := map[string]any{}
		if _, err := c.read.Get(nil, &user); err != nil {
			return time.Time{}, unread(err)
		}
		c.user = user
	}
	pendants := as[map[string]any](c.user["paired_pendants"])
	var device []any
	for _, name := range []string{"client_device_id", "device_key", "capture_device_key"} {
		key := strings.TrimSpace(as[string](row[name]))
		if key == "" {
			continue
		}
		sum := sha256.Sum256([]byte(strings.ToLower(key)))
		for _, stored := range []string{hex.EncodeToString(sum[:])[:32], strings.ToLower(key), key} {
			device = append(device, pairedAt(pendants[stored]))
		}
	}
	paired := []any{c.user["first_device_paired_at"]}
	for _, pendant := range pendants {
		paired = append(paired, pairedAt(pendant))
	}
	for _, dates := range [][]any{device, paired, {c.user["first_pairing_seen_at"]}, {c.user["created_at"]}} {
		if at := earliest(dates...); !at.IsZero() {
			return at, nil
		}
	}
	return time.Time{}, ErrPairingUnknown
}

func pairedAt(pendant any) any { return as[map[string]any](pendant)["first_paired_at"] }

// earliest is the first of the readable times, or the zero time.
func earliest(values ...any) time.Time {
	var times []time.Time
	for _, v := range values {
		if at, ok := pyvalue.Instant(v); ok {
			times = append(times, at)
		}
	}
	if len(times) == 0 {
		return time.Time{}
	}
	return slices.MinFunc(times, time.Time.Compare)
}
