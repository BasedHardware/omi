// Package convwritestore applies tenant-scoped conversation edits under the account fence.
package convwritestore

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

type row = map[string]any
type request = convwrite.Request

// Erasure separates the transactional obligation from physical cleanup.
// Arm must enforce legal hold and persist every purge obligation in tx.
// Purge owns gated, idempotent frame, audio, memory, task and vector cleanup.
type Erasure interface {
	Arm(*docstore.Tx, string, string, bool, map[string]any) (string, error)
	convwrite.Purger
}

// Redis implements the Python sharing hints. A cache hit is never authority.
type Redis struct{ Client *redisx.Client }

// Visibility synchronizes both hints, with a one-day TTL on the owner.
func (r Redis) Visibility(ctx context.Context, c apix.Call, id string, visible bool) error {
	if err := c.Err(); err != nil {
		return err
	}
	key := "memories-visibility:" + id
	script := "redis.call('DEL',KEYS[1]);return redis.call('SREM',KEYS[2],ARGV[1])"
	if visible {
		script = "redis.call('SET',KEYS[1],ARGV[2],'EX',86400);return redis.call('SADD',KEYS[2],ARGV[1])"
	}
	_, err := r.Client.Do(ctx, "EVAL", script, "2", key, "public-memories", id, c.Tenant())
	return err
}

// Store has no default external clients.
type Store struct {
	DB      *docstore.Store
	Clock   clock.Clock
	Codec   crypt.Codec
	Cache   convwrite.Cache
	Jobs    convwrite.Lifecycle
	Erase   Erasure
	Effects convwrite.Effects
}

func unavailable() *apix.Error {
	return convwrite.Refuse(503, "Conversation storage is busy, please retry")
}

func missing() *apix.Error { return convwrite.Refuse(404, "Conversation not found") }
func str(v any) string {
	s, ok := v.(string)
	if !ok {
		return ""
	}
	return s
}

func obj(v any) row {
	m, ok := v.(row)
	if !ok {
		return nil
	}
	return m
}

func list(v any) []any {
	a, ok := v.([]any)
	if !ok {
		return nil
	}
	return a
}

func number(v any) float64 {
	switch n := v.(type) {
	case float64:
		return n
	case int64:
		return float64(n)
	case int:
		return float64(n)
	}
	return 0
}

func stamp(v any) time.Time {
	if t, ok := v.(time.Time); ok {
		return t
	}
	t, err := time.Parse(time.RFC3339Nano, str(v))
	if err != nil {
		return time.Time{}
	}
	return t
}

func ref(uid, id string) (docstore.Ref, error) {
	return docstore.Doc("users", uid, "conversations", id)
}

type record struct {
	data    row
	version time.Time
	ref     docstore.Ref
}

func read(tx *docstore.Tx, uid, id string) (record, error) {
	var d record
	path, err := ref(uid, id)
	if err != nil {
		return d, missing()
	}
	d.ref = path
	d.version, err = tx.GetVersion(path, &d.data)
	if err != nil {
		return d, err
	}
	if d.version.IsZero() {
		return d, missing()
	}
	marker, err := docstore.Doc("users", uid, "deleted_conversations", id)
	if err != nil {
		return d, err
	}
	var tomb row
	exists, err := tx.Get(marker, &tomb)
	if err != nil {
		return d, err
	}
	if exists {
		return d, missing()
	}
	return d, nil
}

func valid(d row) error {
	if d["deleted"] == true || d["recording"] == true {
		return missing()
	}
	if d["is_locked"] == true {
		return convwrite.Refuse(402, "A paid plan is required to access this conversation.")
	}
	return nil
}

// Execute maps failures without exposing provider errors or stored content.
func (s Store) Execute(ctx context.Context, c apix.Call, r request) (apix.Output, error) {
	if err := c.Err(); err != nil {
		return apix.Output{}, err
	}
	if c.Tenant() == "" || s.DB == nil || s.Clock == nil {
		return apix.Output{}, unavailable()
	}
	out, err := s.run(ctx, c, r)
	if err == nil {
		return out, nil
	}
	if refusal, ok := errors.AsType[*apix.Error](err); ok {
		return apix.Output{}, refusal
	}
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return apix.Output{}, &apix.Error{Status: 409, Reason: apix.ReasonAccountDeleting, Detail: "Account deletion in progress"}
	}
	if c.Err() != nil {
		return apix.Output{}, c.Err()
	}
	return apix.Output{}, unavailable()
}

func (s Store) run(ctx context.Context, c apix.Call, r request) (apix.Output, error) {
	switch r.Action {
	case "delete":
		return s.remove(ctx, c, r)
	case "merge":
		return s.merge(ctx, c, r)
	case "reprocess", "email", "link", "auto":
		return s.external(ctx, c, r)
	}
	return s.commit(ctx, c, r, nil)
}

type edit struct {
	request
	uid      string
	now      time.Time
	result   apix.Output
	resolved []string
	patch    row
}

func (s Store) commit(ctx context.Context, c apix.Call, r request, event row) (apix.Output, error) {
	var e edit
	uid := c.Tenant()
	now := s.Clock.Now().UTC()
	version, err := s.DB.FencedCommitTime(ctx, c, uid, func(tx *docstore.Tx) error {
		e = edit{request: r, uid: uid, now: now, patch: row{}, result: apix.Output{Body: row{"status": "Ok"}}}
		d, err := read(tx, e.uid, e.ID)
		if err != nil {
			return err
		}
		if isAssignment(r.Action) {
			d, err = s.bridge(tx, &e, d)
			if err != nil {
				return err
			}
		}
		if err = valid(d.data); err != nil {
			return err
		}
		if err = s.apply(tx, &e, d, event); err != nil {
			return err
		}
		if len(e.patch) == 0 {
			return nil
		}
		return tx.Update(d.ref, e.patch)
	})
	if err != nil {
		return apix.Output{}, err
	}
	return s.after(ctx, c, e, version)
}

func needsMirror(r request) bool {
	switch r.Action {
	case "summary":
		return r.AppID == nil
	case "title", "events", "tasks", "rename", "remove", "link", "auto", "segment", "speaker", "bulk", "text":
		return true
	}
	return false
}

func (s Store) apply(tx *docstore.Tx, e *edit, d record, event row) error {
	m := d.data
	switch e.Action {
	case "title", "starred":
		if e.Action == "title" {
			e.patch["structured.title"] = e.Text
			e.patch["user_title"] = e.Text
			e.patch["summary_due_at"] = nil
			object(m, "structured")["title"] = e.Text
		} else {
			e.patch["starred"] = e.Flag
			m["starred"] = e.Flag
		}
		snap, err := s.snapshot(e.uid, e.ID, m)
		if err != nil {
			return err
		}
		if e.Action == "starred" {
			projectStarred(snap, m, e.now)
		}
		e.result.Body = row{"status": "Ok", "conversation": snap}
	case "visibility":
		if s.Cache == nil {
			return unavailable()
		}
		e.patch["visibility"] = e.Value
		e.patch["owner_uid"] = e.uid
		if e.Value == "private" {
			e.patch["owner_uid"] = docstore.DeleteField
		}
	case "unlink":
		e.patch["calendar_event"] = nil
	case "auto", "link":
		e.patch["calendar_event"] = event
		e.result.Body = event
	case "summary":
		return e.summary(m)
	case "tasks", "events", "rename", "remove":
		return e.structured(m)
	case "segment", "speaker", "bulk":
		return s.assign(e, m)
	case "text":
		return s.correct(tx, e, m)
	case "separate":
		return e.separate(tx, m)
	default:
		return fmt.Errorf("unsupported mutation %q", e.Action)
	}
	return nil
}

func object(m row, k string) row {
	v := obj(m[k])
	if v == nil {
		v = row{}
		m[k] = v
	}
	return v
}

func (e *edit) summary(m row) error {
	e.patch["updated_at"] = e.now
	if e.AppID == nil {
		e.patch["structured.overview"] = e.Text
		e.patch["structured.sections"] = docstore.DeleteField
		// Later processing keeps the user's own words; clearing the text hands it back to Omi.
		if strings.TrimSpace(e.Text) != "" {
			e.patch["user_overview"] = e.Text
			e.patch["summary_due_at"] = nil
			return nil
		}
		e.patch["user_overview"] = nil
		const native = "v3_native_manual_notes_visibility"
		if m[native] != nil && m[native] != false {
			e.patch[native] = nil
			e.patch["v3_notes_written"] = false
			e.patch["summary_covers_through"] = nil
		}
		return nil
	}
	var match row
	for _, v := range list(m["apps_results"]) {
		if obj(v)["app_id"] != *e.AppID {
			continue
		}
		if match != nil {
			return convwrite.Refuse(409, "Multiple summaries share this app ID; edit cannot be targeted safely")
		}
		match = obj(v)
	}
	if match == nil {
		return convwrite.Refuse(404, "App summary not found for this conversation")
	}
	match["content"] = e.Text
	e.patch["apps_results"] = m["apps_results"]
	return nil
}

func (e *edit) structured(m row) error {
	key := "action_items"
	if e.Action == "events" {
		key = "events"
	}
	items := list(obj(m["structured"])[key])
	switch e.Action {
	case "rename":
		// The index says which of several equal rows was edited; a stale one falls back to the wording.
		n := pick(items, e.Old, func(i int, _ row) bool { return e.Index != nil && i == *e.Index })
		if n < 0 {
			return convwrite.Refuse(404, fmt.Sprintf("Action item with description '%s' not found", e.Old))
		}
		obj(items[n])["description"] = e.Text
		e.resolved = append(e.resolved, str(obj(items[n])["target_task_id"]))
	case "remove":
		// Equal rows are told apart by their tick; delete one of them, never all.
		n := pick(items, e.Text, func(_ int, v row) bool { return (v["completed"] == true) == e.Flag })
		if n >= 0 {
			e.resolved = append(e.resolved, str(obj(items[n])["target_task_id"]))
			items = slices.Delete(slices.Clone(items), n, n+1)
		}
	default:
		if err := e.toggle(items, key, m); err != nil {
			return err
		}
	}
	if items == nil {
		items = []any{}
	}
	e.patch["structured."+key] = items
	e.patch["user_"+key+"_revision"] = randomID()
	return nil
}

// pick finds the row with the wording that prefer accepts, else the first with the wording, else -1.
func pick(items []any, description string, prefer func(int, row) bool) int {
	first := -1
	for i, v := range items {
		item := obj(v)
		if item["description"] != description {
			continue
		}
		if prefer(i, item) {
			return i
		}
		if first < 0 {
			first = i
		}
	}
	return first
}

func (s Store) after(ctx context.Context, c apix.Call, e edit, version time.Time) (apix.Output, error) {
	r := e.request
	var err error
	if body := obj(e.result.Body); body != nil {
		if snap := obj(body["conversation"]); snap != nil {
			snap["updated_at"] = version
		}
	}
	if err = c.Err(); err != nil {
		return apix.Output{}, err
	}
	if r.Action == "visibility" {

		if err = s.Cache.Visibility(ctx, c, r.ID, r.Value != "private"); err != nil {
			return apix.Output{}, err
		}
	}
	if s.Effects != nil && len(e.patch) > 0 && needsMirror(r) {
		if err = s.Effects.Mirror(ctx, c, e.request, e.resolved); err != nil && c.Err() != nil {
			return apix.Output{}, c.Err()
		}
	}
	return e.result, nil
}

func (e *edit) toggle(items []any, key string, m row) error {
	for i, n := range e.Indices {
		if n < 0 || n >= len(items) {
			continue
		}
		item := obj(items[n])
		if item == nil {
			return unavailable()
		}
		if key == "events" {
			item["created"] = e.Values[i]
			continue
		}
		item["completed"] = e.Values[i]
		item["completed_at"] = nil
		if item["created_at"] == nil {
			item["created_at"] = m["created_at"]
		}
		if e.Values[i] {
			item["completed_at"] = e.now
		}
		e.resolved = append(e.resolved, str(item["target_task_id"]))
	}
	return nil
}
