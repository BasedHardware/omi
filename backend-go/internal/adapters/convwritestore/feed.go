package convwritestore

import (
	"cmp"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"path"
	"regexp"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	controlID    = "home_feed_control"
	links        = "episode_links"
	policy       = "home:1:0"
	cursorDomain = "omi:home-feed:"
)

const feedFields = `v3_end_record home_sort_at home_display home_display_version home_projection_schema
home_visible home_standalone home_member_count home_sources home_status home_step record_projection_revision
user_title home_starred home_is_locked home_has_tasks home_finished_at home_started_at`

type coverage struct {
	parent, control, authority docstore.Ref
}

func homeRefs(uid string) (coverage, error) {
	hash := sha256.Sum256([]byte(uid))
	r := coverage{}
	var err error
	if r.parent, err = docstore.Doc("users", uid); err != nil {
		return r, err
	}
	if r.control, err = docstore.Doc("users", uid, links, controlID); err != nil {
		return r, err
	}
	r.authority, err = docstore.Doc("batch_pipeline_privacy", hex.EncodeToString(hash[:]))
	return r, err
}

func (r coverage) state(tx *docstore.Tx) (map[string]any, time.Time, error) {
	var authority, control map[string]any
	version, err := tx.GetVersion(r.authority, &authority)
	if err != nil {
		return nil, version, err
	}
	if truthy(authority["blocked"]) || truthy(authority["purging"]) || truthy(authority["memo_blocked"]) {
		return nil, version, convwrite.ErrUnavailable
	}
	_, err = tx.Get(r.control, &control)
	return control, version, err
}

// Feed repeats both authority checks in a new snapshot after projecting the page.
func (s *Store) Feed(ctx context.Context, c apix.Call, q convwrite.Feed) (map[string]any, error) {
	if s.HomeOff {
		return nil, convwrite.ErrHomeOff
	}
	uid := c.Tenant()
	refs, err := homeRefs(uid)
	if err != nil {
		return nil, err
	}
	var out map[string]any
	var version time.Time
	var generation string
	err = s.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		state, v, e := refs.state(tx)
		if e != nil {
			return e
		}
		if state["schema"] != int64(1) || state["ready"] != true || state["ready_members"] != s.ReadyMembers {
			return convwrite.ErrPrepare
		}
		version = v
		generation = field(state["generation"])
		out, e = s.feedPage(tx, refs.parent, uid, q)
		return e
	})
	if err != nil {
		return nil, err
	}
	err = s.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		state, v, e := refs.state(tx)
		if e != nil {
			return e
		}
		if !v.Equal(version) || state["ready"] != true || field(state["generation"]) != generation {
			return convwrite.ErrPrepare
		}
		return nil
	})
	out["generation"] = generation
	return out, err
}

func (s *Store) feedPage(tx *docstore.Tx, parent docstore.Ref, uid string, q convwrite.Feed) (map[string]any, error) {
	scan, err := s.feedScan(uid, q)
	if err != nil {
		return nil, err
	}
	items := []map[string]any{}
	size := 0
	more := true
pages:
	for len(items) < q.Limit && more {
		scan.Limit = min(32, q.Limit-len(items)+1)
		var rows []docstore.ScanRow
		rows, err = tx.ScanChildren(parent, scan)
		if err != nil {
			return nil, err
		}
		more = len(rows) == scan.Limit
		for _, row := range rows[:min(q.Limit-len(items), len(rows))] {

			item, e := s.card(uid, row)
			if e != nil {
				return nil, e
			}
			size += jsonBytes(item, false)
			if len(items) > 0 && size > 262144 {
				more = true
				break pages
			}
			items = append(items, item)
			scan.After = []any{row.Fields["home_sort_at"]}
			scan.AfterPath = row.Path
		}
	}
	next, err := s.pageCursor(uid, scan, more)
	if err != nil {
		return nil, err
	}
	return map[string]any{"items": items, "next_cursor": next, "has_more": more, "truncated": more && len(items) < q.Limit}, nil
}

// json.dumps(default=str) counts spaces after separators. Only the preparation
// budget escapes non-ASCII characters.
func jsonBytes(value any, ascii bool) int {
	switch v := value.(type) {
	case map[string]any:
		n := 2 + max(0, (len(v)-1)*2)
		for k, x := range v {
			n += jsonBytes(k, ascii) + 2 + jsonBytes(x, ascii)
		}
		return n
	case []any:
		n := 2 + max(0, (len(v)-1)*2)
		for _, x := range v {
			n += jsonBytes(x, ascii)
		}
		return n
	case time.Time:
		if v.Nanosecond() == 0 {
			return len("2006-01-02 15:04:05+00:00") + 2
		}
		return len("2006-01-02 15:04:05.000000+00:00") + 2
	case string:
		raw, _ := rules.CanonicalJSON(v, ascii)
		return len(raw)
	default:
		raw, err := json.Marshal(v)
		if err != nil {
			return 0
		}
		return len(raw)
	}
}

func (s *Store) cursor(uid string, at time.Time, id string) string {
	layout := "2006-01-02T15:04:05-07:00"
	if at.Nanosecond() != 0 {
		layout = "2006-01-02T15:04:05.000000-07:00"
	}
	state := map[string]any{"conversation": map[string]any{"after": []string{at.UTC().Format(layout), id}, "done": false}, "episode": map[string]any{"after": nil, "done": true}}
	payload, ok := rules.CanonicalJSON(map[string]any{"v": 1, "p": policy, "u": uid, "s": state}, true)
	if !ok {
		return ""
	}
	sig := s.Codec.Sign([]byte(cursorDomain + payload))
	return base64.RawURLEncoding.EncodeToString(append(sig, payload...))
}

func (s *Store) frontier(uid, raw string) (time.Time, string, error) {
	var token struct {
		U string `json:"u"`
		P string `json:"p"`
		V int    `json:"v"`
		S map[string]struct {
			After []string `json:"after"`
			Done  *bool    `json:"done"`
		} `json:"s"`
	}
	b, err := base64.RawURLEncoding.DecodeString(strings.TrimRight(raw, "="))
	if err != nil || len(b) <= 32 || !hmac.Equal(s.Codec.Sign(append([]byte(cursorDomain), b[32:]...)), b[:32]) {
		return time.Time{}, "", convwrite.ErrCursor
	}
	if json.Unmarshal(b[32:], &token) != nil || token.U != uid || token.P != policy || token.V != 1 || len(token.S) != 2 || token.S["episode"].Done == nil || token.S["conversation"].Done == nil {
		return time.Time{}, "", convwrite.ErrCursor
	}
	a := token.S["conversation"].After
	if len(a) != 2 || !docstore.StorableID(a[1]) {
		return time.Time{}, "", convwrite.ErrCursor
	}
	at, e := time.Parse(time.RFC3339Nano, a[0])
	if e != nil {
		return time.Time{}, "", convwrite.ErrCursor
	}
	return at, a[1], nil
}

type display struct {
	Schema    int    `json:"schema"`
	Title     string `json:"title"`
	Emoji     string `json:"emoji"`
	Preview   string `json:"preview"`
	Available bool   `json:"summary_available"`
	Pending   *bool  `json:"notes_pending,omitempty"`
}

var fallback = regexp.MustCompile(`(?i)^discussion (notes|[0-9]+)$`)

func (s *Store) card(uid string, row docstore.ScanRow) (map[string]any, error) {
	r := row.Fields
	blob := field(r["home_display"])
	if len(blob) > 8192 || r["home_projection_schema"] != int64(1) {
		return nil, convwrite.ErrPrepare
	}
	data, err := s.Codec.Open(uid, blob)
	var d display
	if err != nil || json.Unmarshal(data, &d) != nil || d.Schema != 1 {
		return nil, convwrite.ErrPrepare
	}
	status := cmp.Or(field(r["home_status"]), "completed")
	step := r["home_step"]
	waiting := truthy(r["v3_end_record"]) && status == "completed"
	if waiting {
		status = "processing"
		step, _, err = s.HomeStep(map[string]any{"status": status, "finished_at": r["home_finished_at"]})
		if err != nil {
			return nil, err
		}
		d = display{Title: field(r["user_title"])}
	}
	locked := truthy(r["home_is_locked"])
	if locked {
		d = display{}
	} else if field(r["user_title"]) == "" {
		d.adjustTitle(s.ReadyMembers && r["home_step"] == "ready" && truthy(r["record_projection_revision"]))
	}
	members, ok := r["home_member_count"].(int64)
	if !ok {
		members = 1
	}
	sources, ok := asList(r["home_sources"])
	if !ok {
		sources = []any{}
	}
	id := path.Base(row.Path)
	return map[string]any{"id": "conversation:" + id, "kind": "conversation", "detail_id": id, "sort_at": r["home_sort_at"], "started_at": r["home_started_at"], "finished_at": r["home_finished_at"], "title": d.Title, "emoji": d.Emoji, "preview": d.Preview, "status": status, "home_step": step, "starred": truthy(r["home_starred"]), "is_locked": locked, "has_tasks": !waiting && truthy(r["home_has_tasks"]), "member_count": members, "sources": sources, "summary_available": d.Available, "revision": r["home_display_version"]}, nil
}

func (d *display) adjustTitle(ready bool) {
	if d.Pending != nil && !*d.Pending || d.Pending == nil && ready {
		return
	}
	if strings.TrimSpace(d.Preview) == "" && fallback.MatchString(strings.Join(strings.Fields(d.Title), " ")) {
		d.Title = ""
		if ready {
			d.Title = "Recording"
		}
	}
}

func (s *Store) feedScan(uid string, q convwrite.Feed) (docstore.GroupScan, error) {
	scan := docstore.GroupScan{Collection: "conversations", Fields: strings.Fields(feedFields), Filters: []docstore.Filter{{Field: "home_visible", Operator: "==", Value: true}}, Orders: []docstore.ScanOrder{{Field: "home_sort_at", Descending: true}}, DocumentIDDescending: true}
	if q.Cursor != nil {
		at, id, err := s.frontier(uid, *q.Cursor)
		if err != nil {
			return scan, err
		}
		scan.After = []any{at}
		scan.AfterPath = "users/" + uid + "/conversations/" + id
	}
	return scan, nil
}

func (s *Store) pageCursor(uid string, scan docstore.GroupScan, more bool) (any, error) {
	var next any
	if more {
		at, ok := scan.After[0].(time.Time)
		if !ok {
			return nil, convwrite.ErrPrepare
		}
		next = s.cursor(uid, at, path.Base(scan.AfterPath))
	}
	return next, nil
}
