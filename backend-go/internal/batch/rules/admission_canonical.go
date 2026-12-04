package rules

import (
	"bytes"
	"encoding/json"
	"fmt"
	"strconv"
	"strings"
	"time"
)

// CanonicalAdmission encodes the normalized immutable envelope. All property
// names are fixed ASCII, so sorting them lexically also sorts their UTF-16 units.
func CanonicalAdmission(u Upload) ([]byte, error) {
	archive := make([]map[string]any, 0, len(u.Archive))
	for _, object := range u.Archive {
		archive = append(archive, canonicalObject(object))
	}
	units := make([]map[string]any, 0, len(u.Units))
	for _, unit := range u.Units {
		units = append(units, canonicalUnit(unit))
	}
	binding := map[string]any{
		"source": u.Binding.Source, "client_device_id": u.Binding.ClientDeviceID,
		"client_platform": u.Binding.ClientPlatform, "is_locked": u.Binding.Locked,
		"private_cloud_sync_enabled": u.Binding.PrivateCloudSyncEnabled,
		"data_protection_level":      u.Binding.DataProtectionLevel, "language": u.Binding.Language,
	}
	wire := map[string]any{
		"version": u.Format, "owner_id": u.OwnerID, "engine_epoch": canonicalInteger(u.Epoch),
		"privacy_generation": canonicalInteger(u.PrivacyGeneration), "content_id": u.ContentID,
		"conversation_id": u.ConversationID, "lane": u.Lane, "total_files": u.TotalFiles,
		"archive": archive, "binding": binding, "units": units, "usage_period": u.UsagePeriod,
	}
	var data bytes.Buffer
	encoder := json.NewEncoder(&data)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(wire); err != nil {
		return nil, fmt.Errorf("canonicalize admission: %w", err)
	}
	return canonicalLineSeparators(bytes.TrimSuffix(data.Bytes(), []byte("\n"))), nil
}

// Keep full-width generation identity even when an int64 cannot round-trip as
// binary64. In the digest schema, such values use decimal strings.
func canonicalInteger(n int64) any {
	const maxSafeInteger = 1<<53 - 1
	if n > maxSafeInteger {
		return strconv.FormatInt(n, 10)
	}
	return n
}

func canonicalObject(ref ObjectRef) map[string]any {
	return map[string]any{"uri": ref.URI, "generation": canonicalInteger(ref.Generation)}
}

func canonicalUnit(unit Unit) map[string]any {
	capture := unit.Position.CaptureAt
	if capture == 0 {
		capture = 0 // JSON canonicalization uses the positive representation of zero.
	}
	trust := ""
	if unit.UntrustedCapture {
		trust = "untrusted"
	}
	return map[string]any{
		"segment_id": unit.Key.SegmentID, "ordinal": unit.Ordinal, "capture_at": capture,
		"duration_seconds": unit.DurationSeconds, "unit_kind": unit.Kind, "priority": unit.Priority,
		"fresh_capture": unit.FreshCapture, "audio": canonicalObject(unit.Audio),
		"custody_deadline": unit.CustodyDeadline.UTC().Format(time.RFC3339Nano),
		"conversation_id":  unit.TargetConversationID, "capture_source_conversation_id": unit.CaptureSourceID,
		"source_conversation_ids": append([]string{}, unit.SourceConversationIDs...),
		"timing_store":            unit.TimingStore, "capture_time_trust": trust,
		"language_receipt_enabled": unit.LanguageReceiptEnabled, "requires_compute_admission": unit.RequiresAdmission,
		"route": unit.Route, "funding": unit.Funding, "recognizer": unit.Recognizer,
		"language": unit.Language, "route_reason": unit.RouteReason,
	}
}

// encoding/json always escapes the two Unicode line separators. RFC 8785
// leaves them literal while preserving a literal backslash in the source.
func canonicalLineSeparators(data []byte) []byte {
	var out strings.Builder
	for i := 0; i < len(data); i++ {
		if data[i] != '\\' || i+1 == len(data) {
			out.WriteByte(data[i])
			continue
		}
		switch {
		case bytes.HasPrefix(data[i:], []byte(`\u2028`)):
			out.WriteRune('\u2028')
			i += 5
		case bytes.HasPrefix(data[i:], []byte(`\u2029`)):
			out.WriteRune('\u2029')
			i += 5
		default:
			out.Write(data[i : i+2])
			i++
		}
	}
	return []byte(out.String())
}
