package mcprest

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest/rules"
)

const cursorKind = "rest_get_action_items"

// ErrCursor is the refusal for a malformed or mismatched cursor.
var ErrCursor = errors.New("mcp: invalid cursor")

// Keyset is a position in the stored action-item sync feed.
type Keyset struct {
	At time.Time
	ID string
}

// ListFingerprint binds a cursor to the validated list filters.
func ListFingerprint(completed *bool, dueStart, dueEnd *string) string {
	flag := "null"
	if completed != nil {
		flag = strconv.FormatBool(*completed)
	}
	return fingerprint(`{"completed":` + flag + `,"due_end":` + nullableString(dueEnd) + `,"due_start":` + nullableString(dueStart) + "}")
}

// SyncFingerprint binds a cursor to the validated sync window.
func SyncFingerprint(since string) string {
	return fingerprint(`{"updated_since":` + rules.ASCIIQuote(since) + "}")
}

func fingerprint(canonical string) string {
	hash := sha256.Sum256([]byte(canonical))
	return fmt.Sprintf("%x", hash[:8])
}

func nullableString(value *string) string {
	if value == nil {
		return "null"
	}
	return rules.ASCIIQuote(*value)
}

// EncodeOffset mints an offset cursor for the caller's filters.
func EncodeOffset(uid, fp string, offset int) string {
	return encodeCursor(uid, fp, `{"offset":`+strconv.Itoa(offset)+"}")
}

// EncodeKeyset mints a cursor from the last stored row, preserving nanoseconds.
func EncodeKeyset(uid, fp string, position Keyset) string {
	// DatetimeWithNanoseconds.rfc3339 delegates whole seconds to to_rfc3339.
	layout := time.RFC3339Nano
	if position.At.Nanosecond() == 0 {
		layout = "2006-01-02T15:04:05.000000Z"
	}
	return encodeCursor(uid, fp, `{"ts":`+rules.ASCIIQuote(position.At.UTC().Format(layout))+`,"id":`+rules.ASCIIQuote(position.ID)+"}")
}

func encodeCursor(uid, fp, position string) string {
	payload := `{"v":1,"k":"` + cursorKind + `","u":` + rules.ASCIIQuote(uid) + `,"p":` + position + `,"f":` + rules.ASCIIQuote(fp) + "}"
	return base64.RawURLEncoding.EncodeToString([]byte(payload))
}

func decodeCursor(token, uid, fp string) (map[string]json.RawMessage, error) {
	if token == "" || len(token) > 4096 || strings.ContainsAny(token, "\r\n") {
		return nil, ErrCursor
	}
	data, err := base64.RawURLEncoding.Strict().DecodeString(token)
	if err != nil || !utf8.Valid(data) {
		return nil, ErrCursor
	}
	// Map lookups preserve Python's case-sensitive JSON names.
	var payload map[string]json.RawMessage
	if json.Unmarshal(data, &payload) != nil || string(payload["v"]) != "1" ||
		stringField(payload, "k") != cursorKind || stringField(payload, "u") != uid ||
		stringField(payload, "f") != fp {
		return nil, ErrCursor
	}
	var position map[string]json.RawMessage
	if json.Unmarshal(payload["p"], &position) != nil || position == nil {
		return nil, ErrCursor
	}
	return position, nil
}

func stringField(fields map[string]json.RawMessage, name string) string {
	var value string
	if json.Unmarshal(fields[name], &value) != nil {
		return ""
	}
	return value
}

// DecodeOffset validates the exact offset position type and range.
func DecodeOffset(token, uid, fp string) (int, error) {
	position, err := decodeCursor(token, uid, fp)
	if err != nil {
		return 0, err
	}
	offset, err := strconv.ParseInt(string(position["offset"]), 10, 64)
	if err != nil || offset < 0 || offset > 100_000 {
		return 0, ErrCursor
	}
	return int(offset), nil
}

// DecodeKeyset validates the timestamp and document ID of a sync position.
func DecodeKeyset(token, uid, fp string) (Keyset, error) {
	position, err := decodeCursor(token, uid, fp)
	if err != nil {
		return Keyset{}, err
	}
	stamp, id := stringField(position, "ts"), stringField(position, "id")
	if rules.Strip(id) == "" || strings.Contains(id, "/") {
		return Keyset{}, ErrCursor
	}
	if strings.HasSuffix(stamp, "Z") && !strings.Contains(stamp, ",") {
		if at, err := time.Parse(time.RFC3339Nano, stamp); err == nil && at.Year() > 0 {
			return Keyset{At: at, ID: id}, nil
		}
	}
	date, ok := rules.ParseISO(strings.ReplaceAll(stamp, "Z", "+00:00"))
	if !ok {
		return Keyset{}, ErrCursor
	}
	return Keyset{At: date.Instant(), ID: id}, nil
}
