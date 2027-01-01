package memorystore

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
)

// MCPCursors uses the existing MEMORY_V3_CURSOR_SECRET. It is distinct from
// the owner encryption key and must never be replaced by that key.
type MCPCursors struct {
	Key string
	TTL time.Duration
}

type memoryResume struct {
	After                [3]memoryPoint
	Done                 [3]bool
	Offset, Size, Window int
	Natural, Sparse      bool
}

type streamPosition struct {
	Stamp int64  `json:"updated_at_us"`
	ID    string `json:"memory_id"`
	Index string `json:"index_window_cursor,omitempty"`
}

func memorySources() [3]struct{ scan, done, order string } {
	return [3]struct{ scan, done, order string }{
		{"canonical_scan", "canonical_exhausted", "updated_at"},
		{"historical_updated_scan", "historical_updated_exhausted", "updated_at"},
		{"historical_created_scan", "historical_created_exhausted", "created_at"},
	}
}
func (c MCPCursors) sign(b []byte) []byte {
	mac := hmac.New(sha256.New, []byte(c.Key))
	mac.Write(b)
	return mac.Sum(nil)
}

func (c MCPCursors) invalid() error {
	return mcpoauth.ReadError(400, "Invalid or expired memory cursor. Restart without cursor.")
}

func memoryScope(uid, field string) string {
	// index_window_cursor.query_scope uses spaces after separators.
	u, err := mcpoauth.CursorJSON(uid)
	if err != nil {
		return ""
	}
	return fmt.Sprintf("%x", sha256.Sum256([]byte(fmt.Sprintf(`{"order": "%s", "uid": %s}`, field, u))))
}

func (c MCPCursors) bookmark(uid, field string, p memoryPoint, now time.Time) (string, error) {
	return c.formatBookmark(uid, field, p, now, time.RFC3339Nano)
}

func (c MCPCursors) formatBookmark(uid, field string, p memoryPoint, now time.Time, layout string) (string, error) {
	b, err := mcpoauth.CursorJSON(productRow{"v": 1, "ts": p.Stamp.UTC().Format(layout), "id": p.ID, "issued": now.Unix(), "scope": memoryScope(uid, field)})
	if err != nil {
		return "", err
	}
	sig := c.sign(append([]byte("memory-index-window-v1:"), b...))
	return base64.RawURLEncoding.EncodeToString(append(sig, b...)), nil
}

func (c MCPCursors) openBookmark(uid, field string, p streamPosition, now time.Time) (time.Time, error) {
	var v struct {
		V      int    `json:"v"`
		Issued int64  `json:"issued"`
		Scope  string `json:"scope"`
		ID     string `json:"id"`
		Ts     string `json:"ts"`
	}
	raw, err := base64.RawURLEncoding.Strict().DecodeString(p.Index)
	if err != nil || len(raw) <= sha256.Size {
		return time.Time{}, c.invalid()
	}
	b := raw[sha256.Size:]
	if !hmac.Equal(raw[:sha256.Size], c.sign(append([]byte("memory-index-window-v1:"), b...))) || json.Unmarshal(b, &v) != nil || v.V != 1 || v.ID != p.ID || v.Scope != memoryScope(uid, field) {
		return time.Time{}, c.invalid()
	}
	age := now.Sub(time.Unix(v.Issued, 0))
	t, err := time.Parse(time.RFC3339Nano, v.Ts)
	if err != nil || age < -time.Minute || age > c.TTL || t.UnixMicro() != p.Stamp {
		return time.Time{}, c.invalid()
	}
	return t, nil
}

func (c MCPCursors) seal(uid string, pos memoryResume, now time.Time) (string, error) {
	if c.Key == "" {
		return "", mcpoauth.ReadError(503, "Memory paging unavailable.")
	}
	data := productRow{"schema_version": 3, "source": "universal_mixed_list", "read_mode": "newest_first_mixed", "uid": uid, "include_archive": false, "include_pending_processing": false, "device_scope": "all", "client_device_id": nil, "view": "released", "as_of": nil, "canonical": nil, "historical": nil, "expires_at_epoch_seconds": now.Add(c.TTL).Unix()}
	for i, src := range memorySources() {
		at := pos.After[i]
		data[src.done] = pos.Done[i]
		data[src.scan] = nil
		if at.ID == "" {
			continue
		}
		point := streamPosition{Stamp: at.Stamp.UnixMicro(), ID: at.ID}
		if i > 0 {
			token, err := c.bookmark(uid, src.order, at, now)
			if err != nil {
				return "", err
			}
			point.Index = token
		}
		data[src.scan] = point
	}
	b, err := mcpoauth.CursorJSON(data)
	if err != nil {
		return "", err
	}
	payload := base64.RawURLEncoding.EncodeToString(b)
	return "uml." + payload + "." + base64.RawURLEncoding.EncodeToString(c.sign([]byte(payload))), nil
}

func (c MCPCursors) open(uid, token string, pos *memoryResume, now time.Time) error {
	if c.Key == "" {
		return mcpoauth.ReadError(503, "Memory paging unavailable.")
	}
	parts := strings.Split(token, ".")
	if len(parts) != 3 || parts[0] != "uml" {
		return c.invalid()
	}
	sig, err := base64.RawURLEncoding.Strict().DecodeString(parts[2])
	if err != nil || !hmac.Equal(sig, c.sign([]byte(parts[1]))) {
		return c.invalid()
	}
	raw, err := base64.RawURLEncoding.Strict().DecodeString(parts[1])
	var fields map[string]json.RawMessage
	if err != nil || json.Unmarshal(raw, &fields) != nil || !validMemoryClaims(fields, uid, now) {
		return c.invalid()
	}
	return c.restore(fields, uid, pos, now)
}
func (c MCPCursors) restore(fields map[string]json.RawMessage, uid string, pos *memoryResume, now time.Time) error {
	for i, name := range memorySources() {
		var pt *streamPosition
		if json.Unmarshal(fields[name.scan], &pt) != nil || json.Unmarshal(fields[name.done], &pos.Done[i]) != nil {
			return c.invalid()
		}
		if pt == nil {
			continue
		}
		if pt.Stamp < 0 || !mcpoauth.ValidID(pt.ID) {
			return c.invalid()
		}
		t := time.UnixMicro(pt.Stamp).UTC()
		if i > 0 && pt.Index != "" {
			var err error
			t, err = c.openBookmark(uid, name.order, *pt, now)
			if err != nil {
				return err
			}
		}
		pos.After[i] = memoryPoint{t, pt.ID}
	}
	return nil
}

func validMemoryClaims(f map[string]json.RawMessage, uid string, now time.Time) bool {
	var owner string
	var expiry int64
	if json.Unmarshal(f["uid"], &owner) != nil || owner != uid || json.Unmarshal(f["expires_at_epoch_seconds"], &expiry) != nil || expiry < now.Unix() {
		return false
	}
	for key, value := range map[string]string{"source": `"universal_mixed_list"`, "read_mode": `"newest_first_mixed"`, "schema_version": "3", "include_archive": "false", "include_pending_processing": "false", "device_scope": `"all"`, "client_device_id": "null", "view": `"released"`, "as_of": "null"} {
		if string(f[key]) != value {
			return false
		}
	}
	return f["historical_scan_offset"] == nil && f["historical_exhausted"] == nil
}

func (c MCPCursors) position(q mcpoauth.ReadQuery, uid string) (memoryResume, error) {
	pos := memoryResume{Size: min(200, max(100, 3*q.Limit)), Offset: q.Offset}
	pos.Sparse = q.Updated != nil || q.Reviewed != nil || q.Manual != nil || len(q.Categories) > 0
	pos.Natural = !pos.Sparse && (q.Sort == "updated_desc" || q.Sort == "scoring_desc")
	if pos.Natural {
		pos.Size = min(200, max(10, q.Limit+q.Offset))
	}
	if q.Cursor == "" {
		return pos, nil
	}
	p, err := mcpoauth.Position(q.Cursor, uid, "get_memories", mcpFilters(q))
	if err != nil {
		return pos, err
	}
	return c.resume(pos, p, uid, q.Now)
}
func (c MCPCursors) resume(pos memoryResume, p productRow, uid string, now time.Time) (memoryResume, error) {
	var err error
	token, has := p["uml"].(string)
	if !has || p["offset"] != nil {
		pos.Offset, err = mcpoauth.CursorOffset(p)
		if err != nil {
			return pos, err
		}
	}
	if has {
		if !pos.Natural || p["window"] != nil {
			return pos, c.invalid()
		}
		err = c.open(uid, token, &pos, now)
	} else if p["window"] != nil {
		if pos.Sparse || pos.Natural {
			return pos, c.invalid()
		}
		pos.Window, err = mcpoauth.CursorOffset(productRow{"offset": p["window"]})
		if err != nil || pos.Window >= 5000 {
			return pos, c.invalid()
		}
		pos.Size, err = mcpoauth.CursorOffset(productRow{"offset": p["window_limit"]})
		if err != nil || pos.Size < 1 || pos.Size > 200 {
			return pos, c.invalid()
		}
	}
	return pos, err
}
