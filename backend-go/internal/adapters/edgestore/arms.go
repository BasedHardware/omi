package edgestore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Arms never synthesizes a PostHog acknowledgement in the dark Firestore unit.
type Arms struct{ Docs *docstore.Store }

// Resolve atomically checks profile existence and claims only an absent key.
func (s Arms) Resolve(ctx context.Context, c apix.Call, key string, proposal map[string]any, eligible edge.Eligibility) (string, error) {
	uid := c.Tenant()
	ref, err := docstore.Doc("users", uid)
	if err != nil {
		return "", err
	}
	var arm string
	err = s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		arm = ""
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
			record, valid := records[key].(map[string]any)
			if name, present := record["arm"].(string); valid && present && record["exposed_at"] != nil {
				arm = name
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
		return tx.Merge(ref, map[string]any{"flag_experiments": map[string]any{key: proposal}})
	})
	return arm, err
}
