package conversationviews

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"fmt"
	"path"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// nextCursor mints backend/utils/conversation_page_cursor.py's encode_cursor for the last
// scanned row, so Python honours it. Shapes with a date, folder or starred filter get none.
func (s *Store) nextCursor(owner string, f conversations.Filter, last docstore.ScanRow) string {
	stamp, ok := last.Fields["created_at"].(time.Time)
	if !ok || last.Path == "" || f.Start != nil || f.End != nil || f.Folder != "" || f.Starred != nil {
		return ""
	}
	// query_scope: json.dumps(parameters, sort_keys=True, default=str), then sha256.
	scope := sha256.Sum256([]byte(`{"categories": null, "end_date": null, "folder_id": null, "include_discarded": ` +
		strconv.FormatBool(f.IncludeDiscarded) + `, "sort_field": "created_at", "sources": ` + pyList(f.Sources) +
		`, "starred": null, "start_date": null, "statuses": ` + pyList(f.Statuses) + `, "uid": ` + pyString(owner) + `}`))
	payload := `{"id":` + pyString(path.Base(last.Path)) + `,"issued":` + strconv.FormatInt(f.Now.Unix(), 10) +
		`,"scope":"` + hex.EncodeToString(scope[:]) + `","ts":"` + rfc3339(stamp) + `","v":1}`
	return base64.RawURLEncoding.EncodeToString(append(s.codec.Sign([]byte("conversation-list-cursor-v1:"+payload)), payload...))
}

// rfc3339 is DatetimeWithNanoseconds.rfc3339: six zero digits for a whole second, else the
// nanoseconds without trailing zeros.
func rfc3339(stamp time.Time) string {
	stamp = stamp.UTC()
	if stamp.Nanosecond() == 0 {
		return stamp.Format("2006-01-02T15:04:05") + ".000000Z"
	}
	return stamp.Format("2006-01-02T15:04:05") + "." + strings.TrimRight(fmt.Sprintf("%09d", stamp.Nanosecond()), "0") + "Z"
}

func pyList(values []string) string {
	quoted := make([]string, len(values))
	for i, value := range values {
		quoted[i] = pyString(value)
	}
	return "[" + strings.Join(quoted, ", ") + "]"
}

// pyString is Python's json.dumps of a str with ensure_ascii.
func pyString(value string) string {
	var b strings.Builder
	b.WriteByte('"')
	for _, r := range value {
		switch {
		case r == '"' || r == '\\':
			b.WriteByte('\\')
			b.WriteRune(r)
		case r == '\n':
			b.WriteString(`\n`)
		case r == '\r':
			b.WriteString(`\r`)
		case r == '\t':
			b.WriteString(`\t`)
		case r == '\b':
			b.WriteString(`\b`)
		case r == '\f':
			b.WriteString(`\f`)
		case r >= ' ' && r <= '~':
			b.WriteRune(r)
		case r > 0xffff:
			r -= 0x10000
			fmt.Fprintf(&b, `\u%04x\u%04x`, 0xd800+(r>>10), 0xdc00+(r&0x3ff))
		default:
			fmt.Fprintf(&b, `\u%04x`, r)
		}
	}
	b.WriteByte('"')
	return b.String()
}
