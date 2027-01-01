package listenbatch

import "github.com/BasedHardware/omi/backend-go/internal/pushd"

// Matches CapturePack.encoded and LiveAudioArchive._write. The media
// digest covers length prefixes. Individual digests cover Opus bytes only.
func (a *archive) metadata(w pack, manifest string) row {
	meta := row{"codec": "opus", "sample_rate": rate, "channels": 1, "format": "omi-wal-uint32le-opus-v1",
		"capture_start": w.start, "capture_end": w.end, "sequence_count": len(w.frames), "gap_count": 0,
		"conversation_id": a.p.binding.Conversation, "capture_sha256": digest(w.raw), "pcm_sha256": digest(w.pcm),
		"capture_session_id": a.root, "channel_index": 0, "clock_source": "server_projected", "gap_domain": "server_projected_sample_clock",
		"frame_size": "variable", "source_layout": "mono", "device_model": a.p.binding.Policy.Source,
		"consent_state": "private_cloud_sync_enabled", "consent_scope": "cloud_audio_storage", "consent_version": "unknown",
		"training_consent_state": "unknown", "custody_schema": "audio_custody_v1"}
	if len(w.pcm) == 0 {
		meta["gap_count"] = len(w.frames)
		meta["pcm_sha256"] = nil
		return meta
	}
	meta["frame_schema"] = "audio_frames_v1"
	meta["custody_manifest_path"] = manifest
	if a.shared {
		index(meta, w.frames)
	}
	return meta
}

func index(meta row, frames []frame) {
	first := frames[0].Source
	if first == nil {
		return
	}
	for i, f := range frames {
		s := f.Source
		if s == nil || s.Root != first.Root || s.Epoch != first.Epoch || s.Ordinal != first.Ordinal+int64(i) {
			return
		}
	}
	meta["receipt_root"], meta["receipt_epoch"], meta["receipt_first"], meta["receipt_count"] = first.Root, first.Epoch, first.Ordinal, len(frames)
}

func provenance(raw []byte, meta row, encrypted bool) (map[string]string, error) {
	fields := make([]pushd.JSONMember, 0, len(meta))
	for key, value := range meta {
		var v pushd.JSONValue
		switch val := value.(type) {
		case int:
			v = pushd.JInt(int64(val))
		case int64:
			v = pushd.JInt(val)
		case string:
			v = pushd.JStr(val)
		case float64:
			v = pushd.JFloat(val)
		case nil:
			continue
		default:
			return nil, errCustody
		}
		fields = append(fields, pushd.JSONMember{Key: key, Value: v})
	}
	return pushd.Provenance(raw, fields, encrypted)
}
