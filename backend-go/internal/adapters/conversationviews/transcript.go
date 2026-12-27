// Decode only the reviewed standard transcript shapes into explicit fields.

package conversationviews

import (
	"encoding/json"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func noteTitle(row storedDetail) string {
	if strings.TrimSpace(row.UserTitle) != "" {
		return row.UserTitle
	}
	return row.Structured.Title
}

func (s *Store) decodeTranscript(owner string, row storedDetail) ([]Segment, error) {
	if row.Transcript == nil && !row.Compressed {
		return []Segment{}, nil
	}
	raw, err := standardTranscript(row)
	if err != nil {
		return nil, err
	}
	decoded, err := s.codec.Decode(owner, crypt.Transcript{Segments: raw, Compressed: row.Compressed})
	if err != nil {
		return nil, err
	}
	segments := make([]Segment, 0, len(decoded))
	for _, item := range decoded {
		segment, err := decodeSegment(item)
		if err != nil {
			return nil, err
		}
		segments = append(segments, segment)
	}
	return segments, nil
}

func standardTranscript(row storedDetail) ([]byte, error) {
	switch raw := row.Transcript.(type) {
	case []any:
		if !row.Compressed {
			return json.Marshal(raw)
		}
	case []byte:
		if row.Compressed {
			return json.Marshal(struct {
				Base64 []byte `json:"base64"`
			}{Base64: raw})
		}
	}
	return nil, crypt.ErrUnreadable
}

func decodeSegment(raw []byte) (Segment, error) {
	var fields struct {
		Segment
		Text      *string  `json:"text"`
		Start     *float64 `json:"start"`
		End       *float64 `json:"end"`
		SpeakerID *int     `json:"speaker_id"`
		IsUser    *bool    `json:"is_user"`
	}
	fields.Segment = Segment{Speaker: "SPEAKER_00", Translations: []any{}, SpeechProfileProcessed: true}
	if err := json.Unmarshal(raw, &fields); err != nil ||
		fields.Text == nil || fields.Start == nil || fields.End == nil || fields.IsUser == nil {
		return Segment{}, crypt.ErrUnreadable
	}
	segment := fields.Segment
	segment.Text, segment.Start, segment.End, segment.IsUser = *fields.Text, apix.Float(*fields.Start), apix.Float(*fields.End), *fields.IsUser
	if fields.SpeakerID != nil {
		segment.SpeakerID = *fields.SpeakerID
	} else if _, suffix, ok := strings.Cut(segment.Speaker, "_"); ok {
		if id, err := strconv.Atoi(suffix); err == nil {
			segment.SpeakerID = id
		}
	}
	if segment.IdentityStatus == "" {
		segment.IdentityStatus = "unknown"
		if segment.IsUser {
			segment.IdentityStatus = "user"
		}
	}
	return segment, nil
}
