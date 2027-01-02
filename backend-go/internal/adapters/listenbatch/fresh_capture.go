package listenbatch

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

// Home uses UUID4 hex to distinguish a generated version from legacy data.
func homeVersion() string {
	var id [16]byte
	rand.Read(id[:])
	id[6] = id[6]&15 | 64
	id[8] = id[8]&63 | 128
	return hex.EncodeToString(id[:])
}

// Only empty content can enter through this encoder. The first transcript
// remains the responsibility of the already appointed batch lane.
func (p *Producer) emptyCapture(user row, now time.Time) (row, error) {
	b, i := p.binding, p.fresh()
	level := "standard"
	if b.proof.encrypted {
		level = "enhanced"
	}
	empty, err := i.svc.Codec.ProtectJSON(b.Owner, []byte("[]"), b.proof.encrypted)
	if err != nil {
		return nil, err
	}
	emoji := "💬"
	structured := row{"title": "", "overview": "", "gist": "", "emoji": emoji, "category": "other", "sections": []any{}, "action_items": []any{}, "events": []any{}}
	if i.recording {
		structured = row{}
		emoji = ""
	}
	display, err := json.Marshal(row{"schema": 1, "title": "", "preview": "", "emoji": emoji, "notes_pending": true, "summary_available": false})
	if err != nil {
		return nil, err
	}
	protectedDisplay, err := i.svc.Codec.Seal(b.Owner, display)
	if err != nil {
		return nil, err
	}
	capture := row{
		"id": b.Origin, "status": "in_progress", "source": b.Policy.Source, "language": "en",
		"client_device_id": b.Device, "client_platform": b.Policy.Platform, "visibility": "private",
		"created_at": now, "started_at": now, "finished_at": now, "recorded_start": now, "recorded_end": now, "arrival_at": now, "clock": "live_capture",
		"data_protection_level": level, "private_cloud_sync_enabled": true, "uses_custom_stt": false,
		"record_lane_owner": "batch_live_v1", "server_batch_audio_received": false,
		"listen_quiet_timeout_seconds": b.Timeout.Seconds(), "listen_finalization_requires_byok": false,
		"external_data": row{"server_batch_only": true, "recording_session_id": b.Origin, "recording_origin_id": b.Origin, "conversation_role": "ambient"},
		"structured":    structured, "transcript_segments": empty, "transcript_segments_compressed": true,
		"recording_speaker_scopes": []string{}, "recording_speaker_scopes_at_creation": true,
		"deleted": false, "discarded": false, "is_locked": false, "has_photos": false, "has_content": false, "content_word_units": 0,
		"summary_output_present": false, "home_list_visible": !i.recording, "home_source_version": homeVersion(),
		"home_projection_schema": 1, "home_display": protectedDisplay, "home_display_version": homeVersion(), "home_has_tasks": false,
		"home_sort_at": now, "home_started_at": now,
	}
	if i.recording {
		capture["recording"], capture["terminal_no_derived_effects"] = true, true
		capture["v3_pending"], capture["v3_pending_since"], capture["v3_speech_landed_at"] = true, now, now
	}
	// Every field above already meets config.record_seal_owner.sealable.
	if i.svc.Fresh.goSeals(b.Owner) {
		capture["record_seal_engine"] = "go"
	}
	stampFirstWeek(capture, user, now, i.svc.Fresh.FirstWeek)
	return capture, nil
}

// Preserve the commercial paid-start clock. A renewal does not start a new
// first week. No catalog read or subscription mutation belongs in Claim.
func stampFirstWeek(capture, user row, now time.Time, window time.Duration) {
	sub := get[row](user, "subscription")
	if window <= 0 || sub["prepaid"] == true || sub["status"] != "active" {
		return
	}
	switch sub["plan"] {
	case "unlimited", "architect", "unlimited_v2":
	default:
		return
	}
	start := number(user["paid_since"])
	if at, ok := user["paid_since"].(time.Time); ok {
		start = float64(at.UnixMicro()) / 1e6
	}
	end := int64(start + window.Seconds())
	if !(start > 0 && start <= float64(now.UnixMicro())/1e6 && now.Unix() < end) {
		return
	}
	interval := "unknown"
	from, to := number(sub["current_period_start"]), number(sub["current_period_end"])
	if from > 0 && to > from {
		days := (to - from) / 86400
		if days <= 45 {
			interval = "monthly"
		} else if days >= 300 {
			interval = "yearly"
		}
	}
	capture["first_week_summary"] = row{"policy_id": "first_week_summary.v1", "paid_since": int64(start), "window_end_at": end, "interval": interval}
	capture["first_week_outcome"] = nil
}

// Mark the first buffered frame even on decode failure. Never let a crash
// between the first packet and the first immutable pack prove emptiness.
func (p *Producer) received(ctx context.Context) error {
	return p.transaction(ctx, false, func(tx *docstore.Tx, s *snapshot, now time.Time) error {
		if !p.owns(s, now) || !get[time.Time](s.producer, "boundary_at").After(now) || !s.noBounds() || s.capture["server_batch_audio_received"] != false {
			return listen.ErrBatchFenced
		}
		return tx.Update(s.conversation, row{"server_batch_audio_received": true})
	})
}

func (s *snapshot) noBounds() bool {
	return s.capture["has_content"] == false && s.capture["server_batch_audio_start"] == nil && s.capture["server_batch_audio_end"] == nil
}
