package batchconv

import (
	"encoding/json"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

const groupingField = "speaker_grouping_internal"

// prepareSegments canonicalizes and protects segments for storage. wholeCap applies
// protect_segments' sidecar limit across the whole list, as an inline transcript holds it.
func prepareSegments(codec crypt.Codec, owner string, raw []any, now time.Time, preserve, wholeCap bool) error {
	var count, plaintext, encoded int
	for _, item := range raw {
		row, ok := item.(map[string]any)
		if !ok {
			return crypt.ErrUnreadable
		}
		canonicalizeSegment(row, preserve)
		plain, sealed := protectGrouping(codec, owner, row, now)
		plaintext += plain
		encoded += sealed
		if sealed > 0 {
			count++
		}
	}
	// Python's protect_segments caps sidecars, not transcript length.
	if wholeCap && (count > 256 || plaintext > 64<<10 || encoded > 96<<10) {
		for _, item := range raw {
			delete(asMap(item), groupingField)
		}
	}
	return nil
}

func canonicalizeSegment(row map[string]any, preserve bool) {
	delete(row, scoresField)
	if text := row["original_text"]; text != nil {
		row["text"] = text
	}
	delete(row, "original_text")
	if preserve {
		return
	}
	if text, ok := row["text"].(string); ok {
		row["text"] = strings.TrimSpace(text)
	}
	speaker := strings.TrimSpace(value[string](row, "speaker"))
	if speaker == "" {
		speaker = "SPEAKER_00"
	}
	if _, ok := row["speaker"].(string); ok {
		row["speaker"] = speaker
	}
	if id, ok := row["speaker_id"]; ok {
		if !integerSpeakerID(id) {
			_, suffix, _ := strings.Cut(speaker, "_")
			parsed, err := strconv.ParseInt(strings.TrimSpace(suffix), 10, 64)
			if err != nil {
				parsed = 0
			}
			row["speaker_id"] = parsed
		}
	}
	if _, ok := row["is_user"]; ok {
		row["is_user"] = value[bool](row, "is_user")
	}
	if id, ok := row["person_id"].(string); ok {
		if id = strings.TrimSpace(id); id == "" {
			row["person_id"] = nil
		} else {
			row["person_id"] = id
		}
	}
}

func integerSpeakerID(id any) bool {
	switch n := id.(type) {
	case int, int64: // Assignment rules and Firestore.
		return true
	case json.Number: // Decoded protected transcript.
		_, err := n.Int64()
		return err == nil
	default:
		return false
	}
}

func groupingFields() []string {
	return []string{"provider_speaker", "speaker_grouping_shadow", "speaker_grouping_shadow_expires_at"}
}

func protectGrouping(codec crypt.Codec, owner string, row map[string]any, now time.Time) (plaintext, encoded int) {
	evidence := copyFields(row, groupingFields()...)
	existing := value[string](row, groupingField)
	delete(row, groupingField)
	for _, name := range groupingFields() {
		delete(row, name)
	}
	if len(evidence) == 0 {
		if validGrouping(codec, owner, existing, row["id"]) {
			row[groupingField] = existing
			return 0, len(existing)
		}
		return 0, 0
	}
	if truthy(evidence["speaker_grouping_shadow"]) {
		setDefault(evidence, "speaker_grouping_shadow_expires_at", float64(now.UnixMicro())/1e6+30*24*3600)
	}
	payload, err := json.Marshal(map[string]any{"id": row["id"], "values": evidence})
	if err != nil || len(payload) > 64<<10 {
		return len(payload), 0
	}
	sealed, err := codec.Seal(owner, payload)
	if err != nil {
		return len(payload), 0
	}
	row[groupingField] = sealed
	return len(payload), len(sealed)
}

func validGrouping(codec crypt.Codec, owner, envelope string, id any) bool {
	if envelope == "" || len(envelope) > 96<<10 {
		return false
	}
	opened, err := codec.Open(owner, envelope)
	if err != nil {
		return false
	}
	var record map[string]json.RawMessage
	if json.Unmarshal(opened, &record) != nil {
		return false
	}
	encodedID, err := json.Marshal(id)
	return err == nil && string(record["id"]) == string(encodedID)
}
