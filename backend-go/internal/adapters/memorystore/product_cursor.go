package memorystore

import (
	"crypto/hmac"
	"encoding/base64"
	"encoding/json"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func invalidList(reason string) *apix.Error {
	return &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "invalid_or_stale_cursor:" + reason}
}

func (s *Product) openList(w *listWalk) *apix.Error {
	parts := strings.Split(w.q.Cursor, ".")
	if len(parts) != 3 || parts[0] != "uml" {
		return invalidList("malformed_cursor")
	}
	if s.Cursors.Key == "" {
		return &apix.Error{Status: 503, Reason: memories.HistoryFailure, Detail: "Memory cursor unavailable"}
	}
	if strings.IndexFunc(w.q.Cursor, func(r rune) bool { return r > 127 }) >= 0 {
		return invalidList("malformed_cursor")
	}
	signature := base64.RawURLEncoding.EncodeToString(s.Cursors.sign([]byte(parts[1])))
	if !hmac.Equal([]byte(signature), []byte(parts[2])) {
		return invalidList("invalid_signature")
	}
	raw, err := base64.RawURLEncoding.DecodeString(parts[1])
	var f map[string]json.RawMessage
	if err != nil || json.Unmarshal(raw, &f) != nil {
		return invalidList("malformed_cursor")
	}
	now := s.Clock.Now()
	if reason := listClaims(f, w.uid, w.q, now); reason != "" {
		return invalidList(reason)
	}
	return s.listPositions(w, f, now)
}

func (s *Product) listPositions(w *listWalk, f map[string]json.RawMessage, now time.Time) *apix.Error {
	var pos memoryResume
	if s.Cursors.restore(f, w.uid, &pos, now) != nil {
		return invalidList("malformed_cursor")
	}
	for i, src := range memorySources() {
		if i > 0 && w.indexWindow && pos.After[i].ID != "" {
			var pt streamPosition
			if json.Unmarshal(f[src.scan], &pt) != nil || pt.Index == "" {
				return invalidList("index_window")
			}
		}
		w.streams[i] = listStream{after: pos.After[i], done: pos.Done[i]}
	}
	for i, k := range []string{"canonical", "historical"} {
		var p *streamPosition
		if json.Unmarshal(f[k], &p) != nil {
			return invalidList("malformed_cursor")
		}
		if p != nil {
			w.emitted[i] = memoryPoint{Stamp: time.UnixMicro(p.Stamp).UTC(), ID: p.ID}
		}
	}
	return nil
}
func listClaims(f map[string]json.RawMessage, uid string, q memories.ListQuery, now time.Time) string {
	var expires int64
	if string(f["schema_version"]) != "3" || string(f["source"]) != `"universal_mixed_list"` || string(f["read_mode"]) != `"newest_first_mixed"` || json.Unmarshal(f["expires_at_epoch_seconds"], &expires) != nil {
		return "malformed_cursor"
	}
	if now.Unix() > expires {
		return "cursor_expired"
	}
	var owner, scope, device string
	if json.Unmarshal(f["uid"], &owner) != nil || owner != uid {
		return "uid_mismatch"
	}
	if (string(f["include_archive"]) == "true") != q.Archive {
		return "include_archive_mismatch"
	}
	if string(f["include_pending_processing"]) != "true" {
		return "include_pending_processing_mismatch"
	}
	if (string(f["include_own_sensitive"]) == "true") != q.OwnSensitive {
		return "include_own_sensitive_mismatch"
	}
	var id string
	if q.Device != nil {
		id = *q.Device
	}
	if json.Unmarshal(f["device_scope"], &scope) != nil || scope != q.Scope || json.Unmarshal(f["client_device_id"], &device) != nil || device != id {
		return "device_scope_mismatch"
	}
	if string(f["view"]) != `"released"` {
		return "view_mismatch"
	}
	return ""
}

func position(p memoryPoint) productRow {
	if p.ID == "" {
		return nil
	}
	return productRow{"memory_id": p.ID, "updated_at_us": max(int64(0), p.Stamp.UnixMicro())}
}

func (s *Product) listCursor(w *listWalk) (string, error) {
	now := s.Clock.Now()
	data := productRow{"schema_version": 3, "source": "universal_mixed_list", "read_mode": "newest_first_mixed", "uid": w.uid, "include_archive": w.q.Archive, "include_pending_processing": true, "device_scope": w.q.Scope, "client_device_id": w.q.Device, "view": "released", "as_of": nil, "canonical": position(w.emitted[0]), "historical": position(w.emitted[1]), "expires_at_epoch_seconds": now.Add(s.Cursors.TTL).Unix()}
	if w.q.OwnSensitive {
		data["include_own_sensitive"] = true
	}
	for i, src := range memorySources() {
		st := w.streams[i]
		pt := position(st.after)
		if i > 0 && w.indexWindow && pt != nil {
			layout := time.RFC3339Nano
			if st.after.Stamp.Nanosecond()%1000 == 0 {
				layout = "2006-01-02T15:04:05.000000Z"
			}
			token, err := s.Cursors.formatBookmark(w.uid, src.order, st.after, now, layout)
			if err != nil {
				return "", err
			}
			pt["index_window_cursor"] = token
		}
		data[src.scan] = pt
		data[src.done] = st.done
	}
	raw, err := mcpoauth.CursorJSON(data)
	if err != nil {
		return "", err
	}
	seg := base64.RawURLEncoding.EncodeToString(raw)
	return "uml." + seg + "." + base64.RawURLEncoding.EncodeToString(s.Cursors.sign([]byte(seg))), nil
}
