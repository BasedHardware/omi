package taskspacestail

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Spaces supplies the pilot switch, page signing key and cell dependencies.
type Spaces struct {
	Enabled bool
	Secret  []byte
	Cell    Cell
	Limits  SnapshotLimiter
}

// SnapshotLimiter charges a start or a verified continuation.
type SnapshotLimiter interface {
	SnapshotLimit(context.Context, apix.Call, apix.RateLimit) (apix.Count, error)
}

// Cell must enforce enrollment and the durable wipe fence on each operation.
// Acknowledge returns the persisted monotonic cursor, head and epoch in one read.
type Cell interface {
	Directory(context.Context, apix.Call, string) (cell string, activeOwner bool, err error)
	Snapshot(context.Context, apix.Call, SnapshotQuery) (SnapshotPage, error)
	Mutate(context.Context, apix.Call, Mutation) (MutationResult, error)
	Acknowledge(context.Context, apix.Call, Cursor) (CursorState, error)
}

// CellError carries a public cell failure code and optional resync coordinates.
type CellError struct {
	Code            string
	Boundary, Epoch int64
}

func (e *CellError) Error() string { return e.Code }
func unavailable(code string, retry bool) *apix.Error {
	return refuse(503, Document{"code": code, "retryable": retry})
}

func cellError(err error) error {
	if failure, ok := errors.AsType[*CellError](err); ok {
		switch failure.Code {
		case "cursor_below_floor", "cursor_ahead_of_head":
			key := "floor"
			if failure.Code == "cursor_ahead_of_head" {
				key = "head"
			}
			return refuse(425, Document{"code": "resync_required", "reason": failure.Code, key: failure.Boundary, "epoch": failure.Epoch})
		case "cell_contention":
			return unavailable(failure.Code, true)
		case "entity_not_found":
			return refuse(404, "Entity not found")
		}
	}
	return unavailable("cell_space_unavailable", true)
}

func (s Spaces) admit(ctx context.Context, c apix.Call, sid string) error {
	if sid != c.Tenant() || !matches("^[A-Za-z0-9_.:@-]{1,128}$", sid) {
		return refuse(404, "Space not found")
	}
	if s.Cell == nil {
		return unavailable("directory_routing_unavailable", true)
	}
	label, owner, err := s.Cell.Directory(ctx, c, sid)
	if err != nil {
		return unavailable("directory_routing_unavailable", true)
	}
	if !owner {
		return refuse(404, "Space not found")
	}
	if label == "firestore" {
		return unavailable("space_not_cell_served", false)
	}
	if label != "cell1" {
		return unavailable("directory_routing_unavailable", true)
	}
	return nil
}

func (s Spaces) routes() []apix.Route {
	const prefix = "/v1/spaces/{sid}/"
	p := policy(false)
	p.DataDomain = apix.DomainUserProfile
	p.RateLimit = limit("spaces:snapshot", 30, time.Hour)
	p.RateLimit.Subject = apix.SubjectCustom
	m := policy(true)
	m.DataDomain = p.DataDomain
	m.RateLimit = limit("spaces:mutations", 120, time.Hour)
	a := m
	a.RateLimit = limit("spaces:cursors", 600, time.Minute)
	if !s.Enabled {
		for _, item := range []*apix.Policy{&p, &m, &a} {
			item.Auth = []apix.AuthClass{apix.AuthNone}
			item.Deletion = apix.GateNone
		}
		p.RateLimit = apix.NoRateLimit()
		m.RateLimit = p.RateLimit
		a.RateLimit = p.RateLimit
		m.MaxBodyBytes = apix.BodyNone
		a.MaxBodyBytes = apix.BodyNone
	}
	return []apix.Route{
		route("GET", prefix+"snapshot", p, s.query, s.snapshot),
		route("POST", prefix+"mutations", m, s.mutation, s.mutate),
		route("POST", prefix+"cursors", a, s.cursor, s.ack),
	}
}

// Cursor acknowledges the last applied sequence on one device.
type Cursor struct {
	SID    string `json:"-"`
	Device string `json:"device_id"`
	Last   *int64 `json:"last_seq"`
}

// CursorState is the persisted acknowledgement and its consistent head.
type CursorState struct{ Last, Head, Epoch int64 }

func (s Spaces) cursor(in apix.Input) (Cursor, *apix.Error) {
	var r Cursor
	if !s.Enabled {
		return r, unavailable("spaces_sync_api_disabled", false)
	}
	if !decode(in, &r, true) || !matches("^[A-Za-z0-9_.:@-]{1,128}$", r.Device) || r.Last == nil || *r.Last < 0 {
		return r, invalid("body", "cursor")
	}
	r.SID = in.Path("sid")
	return r, nil
}

func (s Spaces) ack(ctx context.Context, c apix.Call, r Cursor) (apix.Output, error) {
	if err := s.admit(ctx, c, r.SID); err != nil {
		return apix.Output{}, err
	}
	state, err := s.Cell.Acknowledge(ctx, c, r)
	if err != nil {
		return apix.Output{}, cellError(err)
	}
	return body(Document{"status": "ok", "last_seq": state.Last, "head": state.Head, "epoch": state.Epoch}), nil
}

// Mutation is an idempotent revision-checked change.
type Mutation struct {
	SID        string          `json:"-"`
	Entity     string          `json:"entity"`
	ID         string          `json:"entity_id"`
	MutationID string          `json:"client_mutation_id"`
	Revision   json.RawMessage `json:"base_revision"`
	Operation  Operation       `json:"operation"`
}

// Operation patches fields or deletes an entity.
type Operation struct {
	Type   string   `json:"type"`
	Fields Document `json:"fields,omitempty"`
}

// MutationResult holds the applied revision or a conflict with the current row.
type MutationResult struct {
	Conflict      string
	Row           Document
	Revision, Seq int64
	Replayed      bool
}

func validAddress(entity, id string) bool {
	return matches("^[a-z][a-z0-9_]{0,39}$", entity) && id != "" && len([]rune(id)) <= 256 && !strings.ContainsRune(id, 0)
}

func validRevision(raw json.RawMessage) bool {
	var n *int64
	if json.Unmarshal(raw, &n) == nil {
		return n != nil
	}
	var timestamp time.Time
	return json.Unmarshal(raw, &timestamp) == nil
}

func (s Spaces) mutation(in apix.Input) (Mutation, *apix.Error) {
	var m Mutation
	if !s.Enabled {
		return m, unavailable("spaces_sync_api_disabled", false)
	}
	if !decode(in, &m, true) || !validAddress(m.Entity, m.ID) || !matches(stable, m.MutationID) || !validRevision(m.Revision) {
		return m, invalid("body", "mutation")
	}
	m.SID = in.Path("sid")
	var raw struct {
		Operation Document `json:"operation"`
	}
	if !decode(in, &raw, false) || !validOperation(m.Operation, raw.Operation) {
		return m, invalid("body", "operation")
	}
	return m, nil
}

func validOperation(op Operation, raw Document) bool {
	if op.Type == "delete" {
		return len(raw) == 1
	}
	if op.Type != "patch" || op.Fields == nil {
		return false
	}
	encoded, err := asciiJSON(raw)
	if err != nil || len(encoded) > 128*1024 {
		return false
	}
	for k, value := range op.Fields {
		decoded, ok := documentValue(value, false)
		if !ok {
			return false
		}
		op.Fields[k] = decoded
	}
	return true
}

// The singleton binary tag is reserved only inside a document's field values.
func documentValue(value any, encode bool) (any, bool) {
	switch v := value.(type) {
	case []byte:
		return Document{"$bytes": base64.StdEncoding.EncodeToString(v)}, true
	case Document:
		if raw, ok := v["$bytes"]; ok && len(v) == 1 && !encode {
			text, isString := raw.(string)
			data, err := base64.StdEncoding.DecodeString(text)
			return data, isString && err == nil && !strings.ContainsAny(text, "\r\n")
		}
		out := Document{}
		for key, x := range v {
			decoded, ok := documentValue(x, encode)
			if !ok {
				return nil, false
			}
			out[key] = decoded
		}
		return out, true
	case []any:
		out := make([]any, len(v))
		for i, x := range v {
			decoded, ok := documentValue(x, encode)
			if !ok {
				return nil, false
			}
			out[i] = decoded
		}
		return out, true
	}
	return value, true
}

func (s Spaces) mutate(ctx context.Context, c apix.Call, m Mutation) (apix.Output, error) {
	if err := s.admit(ctx, c, m.SID); err != nil {
		return apix.Output{}, err
	}
	result, err := s.Cell.Mutate(ctx, c, m)
	if err != nil {
		return apix.Output{}, cellError(err)
	}
	out := Document{"client_mutation_id": m.MutationID, "entity": m.Entity, "entity_id": m.ID}
	if result.Conflict != "" {
		out["status"] = "conflict"
		out["code"] = result.Conflict
		out["row"] = nil
		if result.Row != nil {
			out["row"], _ = documentValue(result.Row, true)
		}
		return apix.Output{Status: 409, Body: out, Reason: rejected}, nil
	}
	out["status"] = "ok"
	out["rev"] = result.Revision
	out["seq"] = result.Seq
	out["replayed"] = result.Replayed
	return body(out), nil
}

// SpacesUnit leaves the changes feed with review.
func SpacesUnit(s Spaces) apix.Unit {
	routes := s.routes()
	routes[0].Policy.Effect = apix.EffectPureRead
	// Snapshot uses apid's read-only activity switch, as the changes feed does.
	for i := range routes {
		if s.Enabled && routes[i].Policy.Effect == apix.EffectMutation {
			routes[i].Policy.AuthActivity = apix.AuthWithActivityHooks
		}
	}
	return apix.Unit{Name: "spaces", Reasons: Reasons(), Routes: routes}
}
