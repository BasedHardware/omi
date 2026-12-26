package goalstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"maps"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func digest(value string) string {
	sum := sha256.Sum256([]byte(value))
	return hex.EncodeToString(sum[:])
}

func (s *Store) Write(ctx context.Context, call apix.Call, w goals.Write) (goals.Document, error) {
	owner := call.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, unavailable(err)
	}
	now := s.clock.Now().UTC().Truncate(time.Microsecond)
	identity := mutationIdentity(owner, w)
	if w.Operation == goals.Create {
		if w.Key == "" {
			w.ID = "goal_" + strings.ReplaceAll(s.id(), "-", "")[:12]
		} else {
			w.ID = "goal_" + digest(identity)[:12]
		}
	}
	ref, err := goalRef(owner, w.ID)
	if err != nil {
		return nil, missing()
	}
	var release func(context.Context, bool)
	if s.cache != nil && (w.Operation == goals.Patch || w.Operation == goals.Delete) {
		// Python enters the external writer fence only after finding the document.
		if _, err = s.Read(ctx, call, goals.Read{ID: w.ID, Operation: goals.Get}); err != nil {
			return nil, err
		}
		defer s.cache.Begin(ctx, owner)(ctx, false)
	}
	if w.Operation == goals.Lifecycle && w.Fields["relationship_disposition"] == "detach" && s.cache != nil {
		release = s.cache.Begin(ctx, owner)
	}
	var result goals.Document
	var eventID string
	if w.Operation == goals.Progress {
		eventID = "gpe_" + strings.ReplaceAll(s.id(), "-", "")
	}
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		m := mutation{tx: tx, parent: parent, ref: ref, owner: owner, now: now, w: w, eventID: eventID}
		var applyErr error
		result, applyErr = m.apply(identity)
		return applyErr
	})
	if release != nil {
		release(ctx, err == nil)
	} else if err == nil && w.Operation == goals.Lifecycle && s.Lists != nil {
		s.bumpList(ctx, owner)
	}
	if err != nil {
		return nil, unavailable(err)
	}
	switch w.Operation {
	case goals.Append:
		return eventWire(result), nil
	case goals.Delete:
		return goals.Document{"success": true, "deleted_id": w.ID}, nil
	case goals.Create, goals.Patch, goals.Progress, goals.Focus, goals.Unfocus, goals.Lifecycle:
		return goalResponse(result, now), nil
	}
	return nil, unavailable(docstore.ErrPath)
}

type mutation struct {
	tx          *docstore.Tx
	parent, ref docstore.Ref
	owner       string
	now         time.Time
	w           goals.Write
	eventID     string
}

func mutationIdentity(owner string, w goals.Write) string {
	operation := string(w.Operation)
	if w.Operation != goals.Create {
		operation += ":" + w.ID
	}
	return fmt.Sprintf("%s\x1f%d\x1f%s\x1f%s", owner, w.Generation, operation, w.Key)
}

func (m mutation) apply(identity string) (goals.Document, error) {
	var generation int64
	if m.w.Key != "" || m.w.Operation == goals.Create {
		var err error
		generation, err = m.control()
		if err != nil {
			return nil, err
		}
		if m.w.Key != "" && generation != m.w.Generation {
			return nil, conflict("account generation mismatch")
		}
	}
	if m.w.Key == "" || m.w.Operation == goals.Append {
		return m.change(generation)
	}
	receipt, err := docstore.Doc("users", m.owner, "workflow_mutation_receipts", "mutation_"+digest(identity)[:32])
	if err != nil {
		return nil, err
	}
	payload := m.w.Fields
	if m.w.Operation == goals.Create {
		payload = maps.Clone(payload)
		removeNulls(payload)
	}
	hash := requestHash(payload)
	var stored struct {
		Hash   string         `firestore:"request_hash"`
		Result goals.Document `firestore:"result"`
	}
	found, err := m.tx.Get(receipt, &stored)
	if err != nil {
		return nil, err
	}
	if found {
		if stored.Hash != hash {
			return nil, conflict("idempotency key was reused with different content")
		}
		if stored.Result == nil {
			return nil, conflict("idempotent goal mutation receipt is incomplete")
		}
		return normalized(m.w.ID, stored.Result), nil
	}
	result, err := m.change(generation)
	if err != nil {
		return nil, err
	}
	return result, m.tx.Create(receipt, goals.Document{"request_hash": hash, "result": result, "created_at": m.now})
}

func (m mutation) control() (int64, error) {
	ref, err := docstore.Doc("users", m.owner, "task_intelligence_control", "state")
	if err != nil {
		return 0, err
	}
	var data goals.Document
	found, err := m.tx.Get(ref, &data)
	if err != nil || !found {
		return 0, err
	}
	for key, v := range data {
		switch key {
		case "chat_first_ui_enabled":
		case "workflow_mode":
			switch v {
			case "off", "shadow", "read", "write":
			default:
				return 0, conflict("malformed workflow control")
			}
		case "account_generation":
			n, ok := v.(int64)
			if !ok || n < 0 {
				return 0, conflict("malformed workflow control")
			}
		default:
			return 0, conflict("malformed workflow control")
		}
	}
	return integer(data["account_generation"]), nil
}

func (m mutation) change(generation int64) (goals.Document, error) {
	if m.w.Operation == goals.Create {
		return m.create(generation)
	}
	var data goals.Document
	found, err := m.tx.Get(m.ref, &data)
	if err != nil {
		return nil, err
	}
	if !found {
		return nil, missing()
	}
	g := normalized(m.w.ID, data)
	switch m.w.Operation {
	case goals.Focus:
		return m.focus(g)
	case goals.Unfocus:
		if g["status"] != "focused" {
			return g, nil
		}
		return m.update(g, goals.Document{"status": "background", "focus_rank": nil})
	case goals.Lifecycle:
		return m.lifecycle(g, m.w.Fields["status"], m.w.Fields["relationship_disposition"])
	case goals.Delete:
		return m.lifecycle(g, "abandoned", "retain")
	case goals.Append, goals.Progress:
		return m.appendEvent(g)
	case goals.Patch:
		return m.patch(data)
	case goals.Create:
		return nil, docstore.ErrPath
	}
	return nil, docstore.ErrPath
}

func (m mutation) create(generation int64) (goals.Document, error) {
	f := m.w.Fields
	g := fields(f, "title", "why_it_matters", "success_criteria", "horizon_at", "status", "source")
	g["desired_outcome"] = strings.TrimSpace(text(f["desired_outcome"]))
	if g["desired_outcome"] == "" {
		if f["desired_outcome"] != "" {
			return nil, goals.Refuse(422, goals.Validation, "goal title and desired_outcome are required")
		}
		g["desired_outcome"] = f["title"]
	}
	g["id"], g["goal_id"] = m.w.ID, m.w.ID
	g["account_generation"] = generation
	g["focus_rank"] = nil
	g["is_active"] = !ended(g["status"])
	g["latest_progress_sequence"] = int64(0)
	g["created_at"], g["updated_at"] = m.now, m.now
	g["metric"] = nil
	if metric, ok := f["metric"].(goals.Document); ok {
		g["metric"] = metric
		aliases(g, metric)
	}
	return normalized(m.w.ID, g), m.tx.Create(m.ref, g)
}

func (m mutation) update(g, patch goals.Document) (goals.Document, error) {
	patch["updated_at"] = m.now
	if err := m.tx.Update(m.ref, patch); err != nil {
		return nil, err
	}
	maps.Copy(g, patch)
	return normalized(m.w.ID, g), nil
}

func (m mutation) patch(g goals.Document) (goals.Document, error) {
	patch := maps.Clone(m.w.Fields)
	clearMetric := patch["clear_metric"] == true
	delete(patch, "clear_metric")
	raw, explicit := patch["metric"]
	var aliasesPresent bool
	for _, key := range []string{"target_value", "current_value", "min_value", "max_value", "unit"} {
		if patch[key] != nil {
			aliasesPresent = true
		} else {
			delete(patch, key)
		}
	}
	switch {
	case clearMetric || (explicit && raw == nil):
		for _, key := range []string{"metric", "goal_type", "target_value", "current_value", "min_value", "max_value", "unit"} {
			patch[key] = nil
		}
	case explicit:
		metric, ok := raw.(goals.Document)
		if !ok {
			return nil, docstore.ErrPath
		}
		aliases(patch, metric)
	case aliasesPresent:
		metric := storedMetric(g)
		if metric == nil {
			metric = goals.Document{"type": "scale", "current": 0.0, "target": 0.0}
		}
		for wire, key := range map[string]string{"target_value": "target", "current_value": "current", "min_value": "min", "max_value": "max", "unit": "unit"} {
			if v, ok := patch[wire]; ok {
				metric[key] = v
			}
		}
		metric, ok := goals.Metric(metric)
		if !ok {
			return nil, goals.Refuse(422, goals.Validation, "metric min must not exceed max")
		}
		patch["metric"] = metric
		aliases(patch, metric)
	}
	return m.update(g, patch)
}

// Retaining links invalidates list pages without entering the external task writer fence.
func (s *Store) bumpList(ctx context.Context, owner string) {
	key := "ail:ver:" + owner
	if _, err := s.Lists.Incr(ctx, key); err != nil {
		return
	}
	if _, err := s.Lists.Expire(ctx, key, 7*24*time.Hour); err != nil {
		return
	}
}
