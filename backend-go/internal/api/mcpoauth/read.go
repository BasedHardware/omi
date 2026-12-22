package mcpoauth

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ReadQuery carries validated arguments only. Tenant and credential never come
// from JSON-RPC parameters.
type ReadQuery struct {
	HostedMemory, IncludeEvidence, ExcludeBackfill bool
	IncludeInactive, Aggregate, LocalTime          bool
	StartDay, EndDay, App, GroupBy                 string

	FieldSelection any
	IngestedWire   string
	ExplicitFormat bool

	IDs                                                []string
	IncludeTranscript, Outline                         bool
	Completed                                          *bool
	Since, Ingested                                    *time.Time
	Now                                                time.Time
	ID, Query, Sort, Cursor, Kind, Zone, Format        string
	Limit, Offset, MaxSegments, MaxChars               int
	Categories, Fields                                 []string
	Hidden, Summary, Participants, Activity, Sensitive bool
	ReviewArchive                                      bool
	Manual, Reviewed                                   *bool
	Start, End, Updated                                *time.Time
}

// ReadError maps failures into the existing tool error vocabulary.
func ReadError(status int, detail string) *apix.Error { return problem(status, detail) }

type readArgs struct {
	a   object
	err error
}

func (a *readArgs) invalid(k string) {
	if a.err == nil {
		a.err = problem(400, "Invalid "+k)
	}
}
func (a *readArgs) text(k, def string) string {
	if a.a[k] == nil {
		return def
	}
	s, ok := a.a[k].(string)
	if !ok || strings.TrimSpace(s) == "" {
		a.invalid(k)
	}
	return s
}
func (a *readArgs) number(k string, def, low, high int) int {
	if a.a[k] == nil {
		return def
	}
	n, err := strconv.Atoi(fmt.Sprint(a.a[k]))
	if err != nil || n < low || n > high {
		a.invalid(k)
	}
	return n
}
func (a *readArgs) flag(k string, def bool) bool {
	if a.a[k] == nil {
		return def
	}
	v, ok := a.a[k].(bool)
	if !ok {
		a.invalid(k)
	}
	return v
}
func (a *readArgs) optional(k string) *bool {
	if a.a[k] == nil {
		return nil
	}
	b := a.flag(k, false)
	return &b
}
func (a *readArgs) list(k string) []string {
	if a.a[k] == nil {
		return nil
	}
	if raw, ok := a.a[k].(string); ok && k == "fields" {
		var keys []string
		for field := range strings.SplitSeq(raw, ",") {
			if f := strings.TrimSpace(field); f != "" {
				keys = append(keys, f)
			}
		}
		return keys
	}
	v, ok := a.a[k].([]any)
	if !ok || len(v) > 30 {
		a.invalid(k)
		return nil
	}
	out := make([]string, 0, len(v))
	for _, s := range v {
		text, ok := s.(string)
		if !ok || text == "" {
			a.invalid(k)
			return nil
		}
		out = append(out, text)
	}
	return out
}
func (a *readArgs) stamp(k string) *time.Time {
	s := a.text(k, "")
	if s == "" {
		return nil
	}
	v, err := time.Parse(time.RFC3339Nano, s)
	if err != nil {
		a.invalid(k)
	}
	return &v
}

// ParseRead refuses unported views instead of returning a different projection.
func ParseRead(op Operation) (ReadQuery, error) {
	a := readArgs{a: op.Arguments}
	q := ReadQuery{FieldSelection: op.Arguments["fields"], ExplicitFormat: op.Arguments["format"] != nil, Zone: a.text("timezone", ""), Cursor: a.text("cursor", ""), Fields: a.list("fields"), Categories: a.list("categories")}
	// A detail continuation is authoritative even when a client resends
	// its original starting offset. Lists still reject mixed pagination.
	if op.Name != "get_conversation_by_id" || q.Cursor == "" {
		q.Offset = a.number("offset", 0, 0, 100000)
	}
	if q.Zone == "" {
		q.Zone = "UTC"
	}
	loc, err := time.LoadLocation(q.Zone)
	if err != nil || q.Zone == "Local" {
		return q, problem(400, "Invalid timezone")
	}
	if q.Cursor != "" && (q.Offset != 0 || len(q.Cursor) > 4096) {
		a.invalid("cursor")
	}
	switch op.Name {
	case "get_conversations":
		a.conversation(&q, loc)
	case "get_conversation_by_id", "get_conversations_by_ids":
		a.detail(&q, op.Name)
	case "get_action_items", "get_chat_messages":
		a.page(&q, op.Name)
	case "search_transcripts", "search_conversations":
		a.search(&q, op.Name, loc)
	case "get_memories":
		q.HostedMemory = op.RPC
		q.IncludeEvidence = a.flag("include_evidence", false)
		q.ExcludeBackfill = a.flag("exclude_backfill", false)
		a.projection(&q, "id content category created_at updated_at source_at extracted_at conversation_id source_type source_id memory_tier manually_added reviewed visibility tags subject_attribution capture_confidence veracity is_backfill evidence")
		q.Limit = a.number("limit", 20, 1, 100)
		q.Sort = a.text("sort", "created_desc")
		if !slices.Contains([]string{"created_desc", "updated_desc", "manual_first", "scoring_desc"}, q.Sort) {
			a.invalid("sort")
		}
		q.Activity, q.Sensitive = a.flag("include_activity", false), a.flag("include_sensitive", true)
		q.Reviewed, q.Manual = a.optional("reviewed"), a.optional("manually_added")
		q.Updated = a.stamp("updated_after")
	case "search_memories":
		q.Query = a.text("query", "")
		if q.Query == "" {
			a.invalid("query")
		}
		q.Limit = a.number("limit", 10, 1, 20)
	default:
		a.otherRead(&q, op.Name, loc)
	}
	return q, a.err
}
func (a *readArgs) otherRead(q *ReadQuery, name string, loc *time.Location) {
	switch name {
	case "get_user_profile", "get_people":
	case "get_goals":
		q.IncludeInactive = a.flag("include_inactive", false)
	case "get_deleted_conversations":
		q.Limit = a.number("limit", 100, 1, 500)
		q.Since = a.stamp("deleted_since")
		if a.a["deleted_since"] != nil && q.Since == nil {
			a.invalid("deleted_since")
		}
	case "get_x_posts":
		q.Limit = a.number("limit", 50, 1, 200)
		q.Kind = a.text("kind", "")
	case "search_x_posts", "search_action_items":
		q.Query = strings.TrimSpace(a.text("query", ""))
		if q.Query == "" {
			a.invalid("query")
		}
		maximum := 100
		if name == "search_action_items" {
			maximum = 50
		}
		q.Limit = a.number("limit", 10, 1, maximum)
	case "get_screen_activity", "get_daily_summaries":
		a.timeline(q, name, loc)
	default:
		a.invalid("tool")
	}
}

// ValidID accepts a single, bounded Firestore document segment.
func ValidID(s string) bool {
	return s != "" && len(s) <= 1500 && s != "." && s != ".." && strings.TrimSpace(s) == s && !strings.Contains(s, "/") && (!strings.HasPrefix(s, "__") || !strings.HasSuffix(s, "__"))
}

// List cursors share Python's owner, tool and filter fingerprint. A position
// is never authority: the query stays inside the live caller's tenant.
type listPosition struct {
	Version  int    `json:"v"`
	Kind     string `json:"k"`
	Owner    string `json:"u"`
	Filter   string `json:"f"`
	Position object `json:"p"`
}

func fingerprint(filters object) string {
	data, err := CursorJSON(filters)
	if err != nil {
		return ""
	}
	return fmt.Sprintf("%x", sha256.Sum256(data))[:16]
}

// ListCursor encodes a Python-compatible position.
func ListCursor(uid, kind string, filters, pos object) string {
	data, err := json.Marshal(listPosition{1, kind, uid, fingerprint(filters), pos})
	if err != nil {
		return ""
	}
	return base64.RawURLEncoding.EncodeToString(data)
}

// Position verifies a list cursor before using its typed position.
func Position(token, uid, kind string, filters object) (map[string]any, error) {
	data, err := base64.RawURLEncoding.Strict().DecodeString(token)
	var p object
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.UseNumber()
	if err != nil || len(token) > 4096 || !json.Valid(data) || dec.Decode(&p) != nil || p["v"] != json.Number("1") || p["u"] != uid || p["k"] != kind || p["f"] != fingerprint(filters) {
		return nil, problem(400, "Invalid cursor")
	}
	pos, ok := p["p"].(object)
	if !ok {
		return nil, problem(400, "Invalid cursor")
	}
	return pos, nil
}

func (a *readArgs) day(k string, loc *time.Location, end bool) *time.Time {
	val := a.text(k, "")
	if val == "" {
		return nil
	}
	v, err := time.ParseInLocation(time.DateOnly, val, loc)
	if err != nil {
		a.invalid(k)
		return nil
	}
	if end {
		v = v.AddDate(0, 0, 1).Add(-time.Microsecond)
	}
	v = v.UTC()
	return &v
}

func (a *readArgs) conversation(q *ReadQuery, loc *time.Location) {
	q.Limit = a.number("limit", 20, 1, 100)
	q.Start = a.day("start_date", loc, false)
	q.End = a.day("end_date", loc, true)
	if q.Start != nil && q.End != nil && q.Start.After(*q.End) {
		a.invalid("date window")
	}
	q.Kind = a.text("kind", "")
	q.Hidden = a.flag("include_hidden", q.Kind == "media" || q.Kind == "background")
	if !slices.Contains([]string{"", "media", "background", "conversation", "voice_work"}, q.Kind) || q.Kind != "" && q.Offset > 0 {
		a.invalid("kind")
	}
	q.IncludeTranscript = a.flag("include_transcript", false)
	if q.IncludeTranscript {
		a.transcript(q)
	}
	if a.a["updated_since"] != nil {
		a.invalid("updated_since")
	}
	q.Ingested = a.stamp("ingested_since")
	if q.Ingested != nil {
		t := q.Ingested.UTC()
		q.Ingested = &t
		// Python parses Z via DatetimeWithNanoseconds and +00:00 via
		// datetime.fromisoformat. The distinct wire spellings are authenticated.
		if strings.HasSuffix(a.text("ingested_since", ""), "Z") {
			q.IngestedWire = t.Format(time.RFC3339Nano)
			if t.Nanosecond() == 0 {
				q.IngestedWire = t.Format("2006-01-02T15:04:05.000000Z")
			}
		} else {
			q.IngestedWire = ISOTime(t)
		}
	}
	if q.Ingested != nil && (q.Offset != 0 || q.Start != nil || q.End != nil || len(q.Categories) != 0) {
		a.invalid("conversation view")
	}
}

func (a *readArgs) detail(q *ReadQuery, name string) {
	if name == "get_conversations_by_ids" {
		ids := a.list("conversation_ids")
		if len(ids) < 1 || len(ids) > 20 {
			a.invalid("conversation_ids")
		}
		for _, id := range ids {
			if !ValidID(id) {
				a.invalid("conversation_ids")
			}
			if !slices.Contains(q.IDs, id) {
				q.IDs = append(q.IDs, id)
			}
		}
	} else {
		q.ID = a.text("conversation_id", "")
		if !ValidID(q.ID) {
			a.invalid("conversation_id")
		}
	}
	q.Outline = a.text("view", "transcript") == "outline"
	if q.Outline && name != "get_conversation_by_id" {
		a.invalid("view")
	}
	a.transcript(q)
}

func (a *readArgs) transcript(q *ReadQuery) {
	q.Participants = a.flag("include_participants", true)
	q.Summary = a.flag("summary_only", false)
	q.MaxSegments = a.number("max_segments", 500, 1, 500)
	q.MaxChars = a.number("max_chars", 24000, 1, 100000)
	def := "lines"
	if slices.Contains(q.Fields, "transcript_segments") {
		def = "segments"
	}
	q.Format = a.text("format", def)
	if q.Format != "segments" && q.Format != "lines" || !q.Outline && a.text("view", "transcript") != "transcript" {
		a.invalid("transcript view")
	}
}

func (a *readArgs) page(q *ReadQuery, name string) {
	if name == "get_chat_messages" {
		q.Limit = a.number("limit", 50, 1, 200)
		return
	}
	q.Limit = a.number("limit", 100, 1, 500)
	q.Completed = a.optional("completed")
	q.Start = a.day("due_start_date", time.UTC, false)
	q.End = a.day("due_end_date", time.UTC, true)
	q.Since = a.stamp("updated_since")
	if q.Since != nil && (q.Completed != nil || q.Start != nil || q.End != nil || q.Offset != 0) {
		a.invalid("updated_since")
	}
}

func (a *readArgs) search(q *ReadQuery, name string, loc *time.Location) {
	q.Query = strings.Join(strings.Fields(a.text("query", "")), " ")
	if q.Query == "" {
		a.invalid("query")
	}
	q.Start = a.day("start_date", loc, false)
	q.End = a.day("end_date", loc, true)
	if q.Start != nil && q.End != nil && q.Start.After(*q.End) {
		a.invalid("date window")
	}
	if name == "search_conversations" {
		q.Limit = a.number("limit", 10, 1, 100)
		return
	}
	q.Limit = a.number("limit", 10, 1, 20)
	if len([]rune(q.Query)) > 200 {
		a.invalid("query")
	}
	q.ID = a.text("conversation_id", "")
	if q.ID != "" && (!ValidID(q.ID) || q.Cursor != "" || q.Start != nil || q.End != nil) {
		a.invalid("conversation_id")
	}
}

// Offset resolves the visible-row cursor shared by task and chat lists.
func Offset(q ReadQuery, uid, tool string, filters map[string]any) (int, error) {
	if q.Cursor == "" {
		return q.Offset, nil
	}
	pos, err := Position(q.Cursor, uid, tool, filters)
	if err != nil {
		return 0, err
	}
	return CursorOffset(pos)
}

func (a *readArgs) projection(q *ReadQuery, names string) {
	if _, ok := q.FieldSelection.(string); ok {
		a.invalid("fields")
	}
	allowed := strings.Fields(names)
	for _, name := range q.Fields {
		if !slices.Contains(allowed, name) {
			a.invalid("fields")
		}
	}
	slices.Sort(q.Fields)
	q.Fields = slices.Compact(q.Fields)
}

// Project retains identity even when fields is an empty selection.
func Project(row map[string]any, fields []string, identity string) map[string]any {
	if fields == nil {
		return row
	}
	out := object{identity: row[identity]}
	for _, field := range fields {
		if value, ok := row[field]; ok {
			out[field] = value
		}
	}
	return out
}

func (a *readArgs) timeline(q *ReadQuery, name string, loc *time.Location) {
	q.StartDay, q.EndDay = a.text("start_date", ""), a.text("end_date", "")
	q.Start, q.End = a.day("start_date", loc, false), a.day("end_date", loc, true)
	if q.Start != nil && q.End != nil && q.Start.After(*q.End) {
		a.invalid("date window")
	}
	q.LocalTime = a.a["timezone"] != nil
	if name == "get_daily_summaries" {
		a.projection(q, "id date status timezone covered_by_date headline overview day_emoji created_at window_start window_end generated_at covers_until coverage_basis read_contract_version action_items_coverage stats highlights action_items unresolved_questions decisions_made knowledge_nuggets locations conversation_refs memories_learned memories_learned_count memories_learned_coverage")
		q.Limit = a.number("limit", 30, 1, 100)
		return
	}
	q.App = a.text("app", "")
	q.Limit = a.number("limit", 200, 1, 1000)
	q.Aggregate = a.flag("summary", false)
	q.GroupBy = a.text("group_by", "none")
	format := a.text("timestamp_format", "legacy")
	if !slices.Contains([]string{"none", "app", "hour", "day"}, q.GroupBy) || q.Aggregate && (q.GroupBy != "none" || q.Cursor != "") || format != "legacy" && format != "iso_offset" {
		a.invalid("screen activity options")
	}
	q.LocalTime = q.LocalTime || format == "iso_offset"
}
