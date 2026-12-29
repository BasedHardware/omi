package convwritestore

import (
	"bytes"
	"compress/zlib"
	"encoding/hex"
	"encoding/json"
	"io"
	"maps"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/audiospans"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (s Store) receipt(uid string, m row) (row, error) {
	value := m["manual_speaker_assignments"]
	if value == nil {
		return row{}, nil
	}
	if r := obj(value); r != nil {
		return r, nil
	}
	b, ok := value.([]byte)
	if !ok {
		raw, err := s.Codec.Open(uid, str(value))
		if err != nil {
			return nil, err
		}
		b = raw
		if m["manual_speaker_assignments_compressed"] == true {
			b, err = hex.DecodeString(string(raw))
			if err != nil {
				return nil, err
			}
		}
	}
	if m["manual_speaker_assignments_compressed"] == true {
		rd, err := zlib.NewReader(bytes.NewReader(b))
		if err != nil {
			return nil, err
		}
		b, err = io.ReadAll(io.LimitReader(rd, 16<<20))
		closeErr := rd.Close()
		if err != nil || closeErr != nil {
			return nil, crypt.ErrUnreadable
		}
	}
	var receipt row
	if json.Unmarshal(b, &receipt) != nil || receipt == nil {
		return nil, crypt.ErrUnreadable
	}
	return receipt, nil
}

func (s Store) segments(uid string, m row) ([]row, error) {
	v := m["transcript_segments"]
	if v == nil {
		return []row{}, nil
	}
	if a, ok := v.([]row); ok {
		return slices.Clone(a), nil
	}
	if a, ok := v.([]any); ok {
		rows := make([]row, len(a))
		for i, item := range a {
			rows[i] = obj(item)
			if rows[i] == nil {
				return nil, crypt.ErrUnreadable
			}
		}
		return rows, nil
	}
	if b, ok := v.([]byte); ok {
		v = row{"base64": b}
	}
	raw, err := json.Marshal(v)
	if err != nil {
		return nil, err
	}
	data, err := s.Codec.Decode(uid, crypt.Transcript{Segments: raw, Compressed: m["transcript_segments_compressed"] == true})
	if err != nil {
		return nil, err
	}
	rows := make([]row, len(data))
	for i, item := range data {
		if err = json.Unmarshal(item, &rows[i]); err != nil {
			return nil, err
		}
	}
	return rows, nil
}

func project(m row, fields string, defaults row) row {
	for k := range strings.FieldsSeq(fields) {
		if v, ok := m[k]; ok {
			defaults[k] = v
		}
	}
	return defaults
}

func (s Store) snapshot(uid, id string, m row) (row, error) {
	segments, err := s.segments(uid, m)
	if err != nil {
		return nil, err
	}
	if m["has_transcript_corrections"] == true {
		entries, loadErr := s.entries(uid, obj(m["transcript_correction_overlay"]))
		if loadErr != nil {
			return nil, loadErr
		}
		if err = applyEntries(segments, entries); err != nil {
			return nil, err
		}
	}
	for i, v := range segments {
		segments[i] = project(v, "id text original_text speaker speaker_id is_user person_id speaker_label_source start end translations speech_profile_processed stt_provider speaker_id_scope speaker_identity_status", row{"id": legacy(id, i), "is_user": false, "person_id": nil, "speaker": "SPEAKER_00", "translations": []any{}, "speech_profile_processed": true})
	}
	out := project(m, "created_at started_at finished_at updated_at status language source apps_results plugins_results discarded imported starred visibility calendar_event capture_group processing_state summary_retryable audio_files photos geolocation client_processing processing_tier summary_on_open private_cloud_sync_enabled uses_custom_stt app_id external_data is_locked recording kind title_locked",
		row{"id": id, "source": "omi", "status": "completed", "starred": false, "discarded": false, "visibility": "private", "transcript_segments": segments, "transcript_segments_compressed": false, "apps_results": []any{}, "photos": []any{}, "audio_files": []any{}})
	out["structured"] = project(obj(m["structured"]), "title overview gist emoji category sections action_items events note_claims", row{"title": "", "overview": "", "gist": "", "emoji": "💬", "category": "other", "sections": []any{}, "events": []any{}, "action_items": []any{}})
	if err := audiospans.Expand(out); err != nil {
		return nil, err
	}
	return out, nil
}

func (s Store) entries(uid string, m row) ([]row, error) {
	if m == nil {
		return nil, conflict()
	}
	enc := str(obj(m["source"])["review_encrypted_v1"])
	if enc == "" {
		return nil, conflict()
	}
	raw, err := s.Codec.Open(uid, enc)
	if err != nil {
		return nil, err
	}
	var entries []row
	if json.Unmarshal(raw, &entries) != nil || entries == nil {
		return nil, conflict()
	}
	return entries, nil
}

// linePlaces maps a line's id to its index, for ids that only one line has.
func linePlaces(segments []row) map[string]int {
	places, seen := map[string]int{}, map[string]bool{"": true}
	for i, v := range segments {
		id := str(v["id"])
		if seen[id] {
			delete(places, id)
			continue
		}
		places[id], seen[id] = i, true
	}
	return places
}

// lineIndex finds the corrected line by its id. A finished conversation can gain speech from before that line, which
// moves it; the stored index serves lines without an id of their own.
func lineIndex(places map[string]int, entry row) (int, bool) {
	if i, ok := places[str(entry["segment_id"])]; ok {
		return i, true
	}
	return int(number(entry["segment_index"])), false
}

func applyEntries(segments, entries []row) error {
	for i, v := range segments {
		segments[i] = maps.Clone(v)
		segments[i]["original_text"] = v["text"]
	}
	places := linePlaces(segments)
	for _, entry := range entries {
		if entry["undone"] == true {
			continue
		}
		i, byID := lineIndex(places, entry)
		if i < 0 || i >= len(segments) {
			return conflict()
		}
		v := segments[i]
		id := str(v["id"])
		if id == "" && entry["legacy_anchor"] == true {
			id = legacy(str(entry["conversation_id"]), i)
		}
		if id != entry["segment_id"] || (!byID && number(v["start"]) != number(entry["start"])) {
			return conflict()
		}
		if entry["kind"] != "transcript" || entry["before"] != v["text"] {
			return conflict()
		}
		v["text"] = entry["after"]
	}
	return nil
}
