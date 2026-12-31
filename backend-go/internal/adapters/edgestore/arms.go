package edgestore

import (
	"context"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Expose accepts an assignment only when the product event was accepted.
type Expose func(context.Context, string, string, map[string]any) bool

// Arms persists claims separately from the external acknowledgement.
type Arms struct {
	Docs   *docstore.Store
	Expose Expose
}

// Resolve atomically checks profile existence and claims only an absent key.
func (s Arms) Resolve(ctx context.Context, c apix.Call, key string, proposal map[string]any, eligible edge.Eligibility, exposure *edge.Exposure) (string, error) {
	uid := c.Tenant()
	ref, err := docstore.Doc("users", uid)
	if err != nil {
		return "", err
	}
	var record map[string]any
	err = s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		record = nil
		var u map[string]any
		found, e := tx.Get(ref, &u)
		if e != nil || !found {
			return e
		}
		records, ok := u["flag_experiments"].(map[string]any)
		if !ok && u["flag_experiments"] != nil {
			return nil
		}
		if records[key] != nil {
			if stored, valid := records[key].(map[string]any); valid {
				record = stored
			}
			return nil
		}
		var readErr error
		admitted := eligible(u, func(proof, first bool) edge.PendantHistory {
			var h edge.PendantHistory
			h, readErr = pendantHistory(tx, ref, uid, proof, first)
			return h
		})
		if !admitted || readErr != nil {
			return readErr
		}
		record = proposal
		return tx.Merge(ref, map[string]any{"flag_experiments": map[string]any{key: proposal}})
	})
	arm, valid := record["arm"].(string)
	if err != nil || !valid || !slices.Contains(exposure.Arms, arm) {
		return "", err
	}
	if record["exposed_at"] != nil {
		return arm, nil
	}
	if exposure.Refused || s.Expose == nil || !s.Expose(ctx, uid, key, record) {
		exposure.Refused = true
		return "", nil
	}
	return s.mark(ctx, c, ref, key, arm, proposal["assigned_at"])
}

func (s Arms) mark(ctx context.Context, c apix.Call, ref docstore.Ref, key, arm string, at any) (string, error) {
	var served string
	err := s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		served = ""
		var u map[string]any
		found, err := tx.Get(ref, &u)
		if err != nil || !found {
			return err
		}
		records, ok := u["flag_experiments"].(map[string]any)
		if !ok {
			return nil
		}
		current, valid := records[key].(map[string]any)
		if !valid || current["arm"] != arm {
			return nil
		}
		served = arm
		if current["exposed_at"] != nil {
			return nil
		}
		return tx.Merge(ref, map[string]any{"flag_experiments": map[string]any{key: map[string]any{"exposed_at": at}}})
	})
	if err != nil {
		return "", err
	}
	return served, nil
}
