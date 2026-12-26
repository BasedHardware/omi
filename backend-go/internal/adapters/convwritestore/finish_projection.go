package convwritestore

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"maps"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
)

// Validate through the same generated schema used to serve a stored projection.
func (s *Store) candidate(row, raw map[string]any) map[string]any {
	if raw == nil || s.ProjectionOff {
		return nil
	}
	segments, _ := asList(row["transcript_segments"])
	if !matchesTranscript(segments, raw) {
		return nil
	}
	copyRow := maps.Clone(row)
	copyRow["client_processing"] = raw
	b, err := s.FinalBody(copyRow)
	if err != nil {
		return nil
	}
	var validated struct {
		Projection map[string]any `json:"client_processing"`
	}
	dec := json.NewDecoder(bytes.NewReader(b))
	dec.UseNumber()
	if dec.Decode(&validated) != nil {
		return nil
	}
	return convwrite.ProjectionFields(validated.Projection)
}

// The v5 transcript hash frames each UTF-8 field separately, including empty ones.
// A second check in the transaction binds identity to the version being written.
func matchesTranscript(segments []any, projection map[string]any) bool {
	h := sha256.New()
	scopes := map[any]bool{}
	for _, raw := range segments {
		m, _ := asMap(raw)
		text, speaker, person, valid := canonicalText(m)
		if !valid {
			return false
		}
		id, valid := speakerID(m["speaker_id"], speaker)
		if !valid {
			return false
		}
		user := "N"
		switch {
		case m["is_user"] == true:
			user = "Y"
		case m["is_user"] != nil && m["is_user"] != false:
			return false
		case person == "":
			scope := m["speaker_id_scope"]
			if _, ok := scope.(string); !ok {
				scope = nil
			}
			scopes[scope] = true
			if len(scopes) > 1 {
				return false
			}
		}
		for _, part := range []string{speaker, strconv.FormatInt(id, 10), user, person, text} {
			if _, err := fmt.Fprintf(h, "%d\n%s", len(part), part); err != nil {
				return false
			}
		}
	}
	return hex.EncodeToString(h.Sum(nil)) == projection["transcript_sha256"]
}

func speakerID(raw any, label string) (int64, bool) {
	if raw != nil {
		n, ok := raw.(int64)
		return n, ok
	}
	_, suffix, _ := strings.Cut(label, "_")
	if n, err := strconv.ParseInt(suffix, 10, 64); err == nil {
		return n, true
	}
	return 0, true
}

func canonicalText(m map[string]any) (text, speaker, person string, valid bool) {
	text, ok := m["text"].(string)
	speaker, hasSpeaker := m["speaker"].(string)
	person, hasPerson := m["person_id"].(string)
	valid = ok && text == strings.TrimSpace(text) && (hasSpeaker || m["speaker"] == nil) && speaker == strings.TrimSpace(speaker) && (hasPerson || m["person_id"] == nil) && person == strings.TrimSpace(person)
	if speaker == "" {
		speaker = "SPEAKER_00"
	}
	return
}
