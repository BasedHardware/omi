package batchconv

import (
	"crypto/sha256"
	"encoding/hex"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	quarantineField        = "pre_pairing_quarantined"
	quarantineReason       = "pre_account_untrusted_capture"
	quarantineExpiresField = "pre_pairing_quarantine_expires_at"
	quarantineHoldField    = "pre_pairing_quarantine_hold"
	quarantineSkewMargin   = 15 * time.Minute
	quarantineRetention    = 30 * 24 * time.Hour
	deviceKeyHashLength    = 32
	// firstUseField on users/{uid} is when the first Omi recording with a trusted clock started, firstUseCheckedField
	// when that was looked up.
	firstUseField        = "first_omi_use_at"
	firstUseCheckedField = "first_omi_use_checked_at"
	// newPairingWindow is pre_pairing_quarantine.NEW_PAIRING_WINDOW.
	newPairingWindow = 24 * time.Hour
)

func isPrePairingQuarantined(row map[string]any) bool {
	if row == nil {
		return false
	}
	return truthy(row[quarantineField]) || value[string](row, "home_hidden_reason") == quarantineReason
}

func hashDeviceKey(deviceKey string) string {
	trimmed := strings.ToLower(strings.TrimSpace(deviceKey))
	if trimmed == "" {
		return ""
	}
	sum := sha256.Sum256([]byte(trimmed))
	return hex.EncodeToString(sum[:])[:deviceKeyHashLength]
}

func parsePolicyTime(raw any) time.Time {
	switch v := raw.(type) {
	case time.Time:
		if !v.IsZero() {
			return v.UTC()
		}
	case *time.Time:
		if v != nil && !v.IsZero() {
			return v.UTC()
		}
	case string:
		trimmed := strings.TrimSpace(v)
		if trimmed == "" {
			return time.Time{}
		}
		for _, layout := range []string{time.RFC3339Nano, time.RFC3339, "2006-01-02T15:04:05.999999999", "2006-01-02T15:04:05"} {
			if parsed, err := time.Parse(layout, trimmed); err == nil {
				return parsed.UTC()
			}
		}
	case int64:
		if v > 0 {
			return time.Unix(v, 0).UTC()
		}
	case float64:
		if v > 0 {
			return partTime(v)
		}
	}
	return time.Time{}
}

// resolvePairingAnchor mirrors backend/utils/conversations/pre_pairing_quarantine.py:resolve_pairing_anchor:
//  1. paired_pendants[sha256(lower(trim(client_device_id)))[:32]].first_paired_at
//  2. paired_pendants[*].first_paired_at / first_device_paired_at, see pairingAnchor
//  3. first_pairing_seen_at
//  4. created_at fallback
func resolvePairingAnchor(policy map[string]any, clientDeviceID string, arrived time.Time) time.Time {
	if policy == nil {
		return time.Time{}
	}
	pendants, ok := policy["paired_pendants"].(map[string]any)
	if !ok {
		pendants = nil
	}
	if pairedAt := devicePairingAnchor(pendants, clientDeviceID); !pairedAt.IsZero() {
		return pairedAt
	}
	if anchor := pairingAnchor(policy, pendants, arrived); !anchor.IsZero() {
		return anchor
	}
	if seenAt := parsePolicyTime(policy["first_pairing_seen_at"]); !seenAt.IsZero() {
		return seenAt
	}
	return parsePolicyTime(policy["created_at"])
}

func devicePairingAnchor(pendants map[string]any, clientDeviceID string) time.Time {
	trimmed := strings.TrimSpace(clientDeviceID)
	if len(pendants) == 0 || trimmed == "" {
		return time.Time{}
	}
	candidates := []string{
		hashDeviceKey(trimmed),
		strings.ToLower(trimmed),
		trimmed,
	}
	for _, key := range candidates {
		if key == "" {
			continue
		}
		entry, ok := pendants[key].(map[string]any)
		if !ok {
			continue
		}
		if pairedAt := parsePolicyTime(entry["first_paired_at"]); !pairedAt.IsZero() {
			return pairedAt
		}
	}
	return time.Time{}
}

// pairingAnchor is PairingDates.for_arrival: the first pairing, or for what arrived after the first use was looked up
// the latest pairing in whose first day the recording arrived, else the first use.
func pairingAnchor(policy, pendants map[string]any, arrived time.Time) time.Time {
	stamps := []time.Time{parsePolicyTime(policy["first_device_paired_at"])}
	for _, raw := range pendants {
		if entry, ok := raw.(map[string]any); ok {
			stamps = append(stamps, parsePolicyTime(entry["first_paired_at"]))
		}
	}
	var earliest, recent time.Time
	for _, at := range stamps {
		if at.IsZero() {
			continue
		}
		if earliest.IsZero() || at.Before(earliest) {
			earliest = at
		}
		if !arrived.Before(at) && arrived.Before(at.Add(newPairingWindow)) && at.After(recent) {
			recent = at
		}
	}
	firstUse, checked := parsePolicyTime(policy[firstUseField]), parsePolicyTime(policy[firstUseCheckedField])
	if earliest.IsZero() || firstUse.IsZero() || checked.IsZero() || arrived.Before(checked) {
		return earliest
	}
	if !recent.IsZero() {
		return recent
	}
	if firstUse.Before(earliest) {
		return firstUse
	}
	return earliest
}

func shouldQuarantineUntrustedCapture(row session.Session, policy map[string]any, arrived time.Time) bool {
	if !row.Metadata.UntrustedCapture {
		return false
	}
	if held := row.Metadata.HoldAcceptedAt; held != nil {
		arrived = *held
	}
	anchor := resolvePairingAnchor(policy, row.Metadata.ClientDeviceID, arrived)
	if anchor.IsZero() {
		return false
	}
	captureStart := partTime(row.CaptureStart)
	captureEnd := partTime(row.CaptureEnd)
	earliest := captureStart
	if captureEnd.Before(earliest) {
		earliest = captureEnd
	}
	return earliest.Before(anchor.Add(-quarantineSkewMargin))
}

func stampQuarantineFields(fields, existing, policy map[string]any, now time.Time) {
	fields[quarantineField] = true
	fields["home_hidden"] = true
	fields["home_hidden_reason"] = quarantineReason
	fields["home_list_visible"] = false
	fields["terminal_no_derived_effects"] = true
	fields["status"] = "completed"
	fields["tile_state"] = "done"
	fields["v3_process_pending"] = false
	fields["v3_unlocked"] = false
	fields["summary_due_at"] = nil
	fields["summary_first_pending_at"] = nil

	held := truthy(policy[quarantineHoldField]) || truthy(existing[quarantineHoldField]) || truthy(fields[quarantineHoldField])
	if held {
		fields[quarantineHoldField] = true
		if existing != nil && existing[quarantineExpiresField] != nil {
			fields[quarantineExpiresField] = nil
		} else {
			delete(fields, quarantineExpiresField)
		}
		return
	}
	priorExpires := parsePolicyTime(existing[quarantineExpiresField])
	if existing != nil && isPrePairingQuarantined(existing) && !priorExpires.IsZero() {
		fields[quarantineExpiresField] = priorExpires
	} else {
		fields[quarantineExpiresField] = now.UTC().Add(quarantineRetention)
	}
}
