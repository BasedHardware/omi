// Decode only the reviewed standard transcript shapes into explicit fields.

package conversationviews

import (
	"encoding/json"
	"strings"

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
		var fields segmentFields
		if err := json.Unmarshal(item, &fields); err != nil ||
			fields.Text == nil || fields.Start == nil || fields.End == nil || fields.IsUser == nil {
			return nil, crypt.ErrUnreadable
		}
		segments = append(segments, Segment{
			ID: fields.ID, Text: *fields.Text, Start: *fields.Start, End: *fields.End, IsUser: *fields.IsUser,
		})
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
