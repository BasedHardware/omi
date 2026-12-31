package workstreamstore

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

const workstreamCollection = "workstreams"

func stableDocumentID(prefix string, parts ...string) string {
	sum := sha256.Sum256([]byte(strings.Join(parts, "\x1f")))
	return prefix + "_" + hex.EncodeToString(sum[:16])
}

func eventRefs(owner, streamID, eventID string) (docstore.Ref, docstore.Ref, error) {
	parent, err := docstore.Doc("users", owner, workstreamCollection, streamID)
	if err != nil {
		return docstore.Ref{}, docstore.Ref{}, err
	}
	event, err := docstore.Doc("users", owner, workstreamCollection, streamID, "events", eventID)
	return parent, event, err
}

// AppendEvent adds an event and advances the parent's sequence in one fenced transaction.
func (s *Store) AppendEvent(ctx context.Context, call apix.Call, in workstreams.EventAppend) (workstreams.Event, error) {
	owner := call.Tenant()
	id := stableDocumentID("wse", owner, in.WorkstreamID, strconv.FormatInt(in.Generation, 10), in.Key)
	parent, event, err := eventRefs(owner, in.WorkstreamID, id)
	if err != nil {
		return workstreams.Event{}, err
	}
	now := s.clock.Now().UTC().Truncate(time.Microsecond)
	base := workstreams.Event{EventProposal: in.Proposal, ID: id, WorkstreamID: in.WorkstreamID, CreatedAt: now}
	var result workstreams.Event
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		if generationErr := checkGeneration(tx, owner, in.Generation); generationErr != nil {
			return generationErr
		}
		sequence, generationErr := parentSequence(tx, parent, in.Generation)
		if generationErr != nil {
			return generationErr
		}
		var existing workstreams.Event
		exists, writeErr := tx.Get(event, &existing)
		if writeErr != nil {
			return writeErr
		}
		if exists {
			if existing.Evidence == nil {
				existing.Evidence = []workstreams.EvidenceRef{}
			}
			result = existing
			return replayEvent(existing, in.Proposal)
		}
		result = base
		result.Sequence = sequence + 1
		if writeErr := tx.Create(event, result); writeErr != nil {
			return writeErr
		}
		return tx.Update(parent, map[string]any{"latest_event_sequence": result.Sequence, "last_meaningful_progress_at": now, "updated_at": now})
	})
	return result, err
}

// WorkflowControlError reports malformed stored state without exposing its contents.
type WorkflowControlError struct{}

func (*WorkflowControlError) Error() string { return "malformed workflow control" }
func (*WorkflowControlError) Unwrap() error { return workstreams.ErrWorkflowConflict }

func checkGeneration(tx *docstore.Tx, owner string, expected int64) error {
	ref, err := docstore.Doc("users", owner, "task_intelligence_control", "state")
	if err != nil {
		return err
	}
	var control map[string]any
	if _, err := tx.Get(ref, &control); err != nil {
		return err
	}
	var generation int64
	for field, value := range control {
		switch field {
		case "chat_first_ui_enabled":
		case "account_generation":
			number, ok := value.(int64)
			if !ok || number < 0 {
				return &WorkflowControlError{}
			}
			generation = number
		case "workflow_mode":
			switch value {
			case "off", "shadow", "read", "write":
			default:
				return &WorkflowControlError{}
			}
		default:
			return &WorkflowControlError{}
		}
	}
	if generation != expected {
		return workstreams.ErrWorkflowConflict
	}
	return nil
}

func parentSequence(tx *docstore.Tx, parent docstore.Ref, expected int64) (int64, error) {
	var row struct {
		Generation int64 `firestore:"account_generation"`
		Sequence   int64 `firestore:"latest_event_sequence"`
	}
	exists, err := tx.Get(parent, &row)
	switch {
	case err != nil:
		return 0, err
	case !exists:
		return 0, workstreams.ErrWorkflowMissing
	case row.Generation != expected:
		return 0, workstreams.ErrWorkflowConflict
	case row.Sequence < 0 || row.Sequence == math.MaxInt64:
		return 0, errors.New("invalid workstream sequence")
	default:
		return row.Sequence, nil
	}
}

func replayEvent(stored workstreams.Event, proposal workstreams.EventProposal) error {
	if !stored.Valid() {
		return errors.New("invalid stored journal event")
	}
	prior, err := json.Marshal(stored.EventProposal)
	if err != nil {
		return err
	}
	next, err := json.Marshal(proposal)
	if err != nil {
		return err
	}
	if !bytes.Equal(prior, next) {
		return workstreams.ErrWorkflowConflict
	}
	return nil
}

// ListEvents reads the next sequence window in the owner's fenced snapshot.
func (s *Store) ListEvents(ctx context.Context, call apix.Call, page workstreams.EventPage) ([]workstreams.Event, error) {
	var events []workstreams.Event
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var err error
		events, err = listEvents(tx, page)
		if err == nil {
			events, err = visibleEvents(tx, events)
		}
		return err
	})
	return events, err
}

// Check the evidence of the selected window without refilling filtered slots.
func visibleEvents(tx docstore.TenantReadTx, events []workstreams.Event) ([]workstreams.Event, error) {
	removed, err := removedEventConversations(tx, events)
	if err != nil {
		return nil, err
	}
	return slices.DeleteFunc(events, func(event workstreams.Event) bool {
		return eventHiddenByRemovedSource(event, removed)
	}), nil
}

func removedEventConversations(tx docstore.TenantReadTx, events []workstreams.Event) (map[string]bool, error) {
	var ids []string
	for _, event := range events {
		for _, ref := range event.Evidence {
			if ref.Kind == "conversation" {
				ids = append(ids, ref.ID)
			}
		}
	}
	removed := map[string]bool{}
	for batch := range slices.Chunk(ids, 500) {
		markers, err := tx.GetMany("deleted_conversations", batch)
		if err != nil {
			return nil, &apix.Error{Status: 503, Reason: workstreams.ReasonEventVisibility, Detail: "Events temporarily unavailable"}
		}
		for i, m := range markers {
			if m.Exists && !pyvalue.Truthy(m.Fields["kept_by_merge"]) && !pyvalue.Truthy(m.Fields["sync_merged_into"]) {
				removed[batch[i]] = true
			}
		}
	}
	return removed, nil
}

func eventHiddenByRemovedSource(event workstreams.Event, removed map[string]bool) bool {
	linked := false
	for _, ref := range event.Evidence {
		if ref.Kind != "conversation" {
			continue
		}
		if !removed[ref.ID] {
			return false
		}
		linked = true
	}
	return linked
}

func listEvents(tx docstore.TenantReadTx, page workstreams.EventPage) ([]workstreams.Event, error) {
	var events = []workstreams.Event{}
	rows, scanErr := tx.ScanChildren([]string{workstreamCollection, page.WorkstreamID}, docstore.GroupScan{
		Collection: "events", Filters: []docstore.Filter{{Field: "sequence", Operator: ">", Value: page.After}},
		Orders: []docstore.ScanOrder{{Field: "sequence"}}, Limit: page.Limit,
		FullDocument: true, // Extra fields invalidate a stored model.
	})
	if scanErr != nil {
		return nil, scanErr
	}
	for _, row := range rows {
		event, ok := decodeEventRow(row.Fields)
		if ok {
			events = append(events, event)
		}
	}
	return events, nil
}

func decodeEventRow(fields map[string]any) (workstreams.Event, bool) {
	raw, err := json.Marshal(fields)
	if err != nil {
		return workstreams.Event{}, false
	}
	var event workstreams.Event
	event.Evidence = []workstreams.EvidenceRef{}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&event); err != nil || !event.Valid() {
		return workstreams.Event{}, false
	}
	return event, true
}
