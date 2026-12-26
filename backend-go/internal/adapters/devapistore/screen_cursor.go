package devapistore

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

const screenCursorKind = "developer_screen_activity"

type screenPosition struct {
	Time string `json:"ts"`
	ID   string `json:"id"`
	App  any    `json:"app"`
}

type screenCursor struct {
	Version     int            `json:"v"`
	Kind        string         `json:"k"`
	Owner       string         `json:"u"`
	Position    screenPosition `json:"p"`
	Fingerprint string         `json:"f"`
}

func screenFingerprint(q developer.ScreenQuery) (string, error) {
	body, err := pythonCursorJSON(map[string]any{
		"app": q.App, "end": screenCursorDate(q.End), "group_by": "none", "start": screenCursorDate(q.Start),
	})
	if err != nil {
		return "", err
	}
	hash := sha256.Sum256(body)
	return hex.EncodeToString(hash[:8]), nil
}

func screenCursorDate(stamp *time.Time) *string {
	if stamp == nil {
		return nil
	}
	layout := "2006-01-02T15:04:05+00:00"
	if stamp.Nanosecond() != 0 {
		layout = "2006-01-02T15:04:05.000000+00:00"
	}
	formatted := stamp.UTC().Format(layout)
	return &formatted
}

func encodeScreenCursor(owner, fingerprint string, position screenPosition) (string, error) {
	payload, err := pythonCursorJSON(screenCursor{
		Version: 1, Kind: screenCursorKind, Owner: owner, Position: position, Fingerprint: fingerprint,
	})
	if err != nil {
		return "", err
	}
	return base64.RawURLEncoding.EncodeToString(payload), nil
}

// The envelope is client-controlled. The scan still uses the authenticated
// owner's collection and the request's validated predicates.
func decodeScreenCursor(token, owner, fingerprint string) (screenPosition, bool) {
	if token == "" || len(token) > 4096 {
		return screenPosition{}, false
	}
	body, err := base64.RawURLEncoding.DecodeString(strings.TrimRight(token, "="))
	var cursor screenCursor
	if err != nil || json.Unmarshal(body, &cursor) != nil || cursor.Version != 1 ||
		cursor.Kind != screenCursorKind || cursor.Owner != owner || cursor.Fingerprint != fingerprint {
		return screenPosition{}, false
	}
	position := cursor.Position
	_, err = docstore.Doc(screenCollection, position.ID)
	return position, err == nil && strings.TrimSpace(position.ID) != "" && position.Time != ""
}

func pythonCursorJSON(value any) ([]byte, error) { return pyvalue.CompactJSON(value) }
