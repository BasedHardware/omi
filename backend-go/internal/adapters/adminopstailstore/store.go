// Package adminopstailstore implements fenced operations for adminopstail.
package adminopstailstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"path"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Store uses the injected data plane and shared stage cache.
type Store struct {
	DB    *docstore.Store
	Cache *redisx.Client
}

// target binds authenticated service calls to the single explicitly authorized owner.
// The liveness function is checked by docstore again before commit.
type target struct {
	owner string
	check func() error
}

func (t target) Tenant() string { return t.owner }
func (t target) Err() error     { return t.check() }

func (s Store) fence(ctx context.Context, c apix.Call, uid string, destructive bool, write func(*docstore.Tx) error) error {
	if uid == "" || !allowed(c, uid) {
		return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "invalid owner"}
	}
	run := s.DB.Fenced
	if write == nil {
		run = s.DB.FencedRead
	}
	err := run(ctx, target{uid, c.Err}, uid, func(tx *docstore.Tx) error {
		if destructive {
			if err := checkHold(tx, uid); err != nil {
				return err
			}
		}
		if write == nil {
			return nil
		}
		return write(tx)
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return &apix.Error{Status: 409, Reason: apix.ReasonAccountDeleting, Detail: "target_deleting"}
	}
	return err
}

func allowed(c apix.Call, uid string) bool {
	a := c.Principal().Class
	if a == apix.AuthFirebaseUser {
		return c.Tenant() == uid
	}
	return a == apix.AuthAdminKey || a == apix.AuthSupportCaller || a == apix.AuthInternalOIDC
}

func checkHold(tx *docstore.Tx, uid string) error {
	ref, err := docstore.Doc("legal_holds", uid)
	if err != nil {
		return err
	}
	var data map[string]any
	found, err := tx.Get(ref, &data)
	if err != nil || !found {
		return err
	}
	active, ok := data["active"].(bool)
	if !ok || data["schema_version"] != "legal_hold.v1" || data["issuer"] != "admin" && data["issuer"] != "legal_hold_service" {
		return &apix.Error{Status: 503, Reason: apix.ReasonGateUnavailable, Detail: "legal hold unavailable"}
	}
	if active {
		return &apix.Error{Status: 409, Reason: apix.ReasonForbidden, Detail: "legal hold active"}
	}
	return nil
}

// Check is a precondition only. A remote executor must fence its own commit.
func (s Store) Check(ctx context.Context, c apix.Call, uid string, destructive bool) error {
	return s.fence(ctx, c, uid, destructive, nil)
}

// FairUse updates the event or merges the state and invalidates its cached stage.
func (s Store) FairUse(ctx context.Context, c apix.Call, uid, event string, fields map[string]any) error {
	if c.Principal().Class != apix.AuthAdminKey {
		return docstore.ErrOwnerMismatch
	}
	err := s.fence(ctx, c, uid, true, func(tx *docstore.Tx) error {
		collection, id := "fair_use_state", "current"
		if event != "" {
			collection, id = "fair_use_events", event
		}
		ref, err := docstore.Doc("users", uid, collection, id)
		if err != nil {
			return err
		}
		if event != "" {
			return tx.Update(ref, fields)
		}
		return tx.Merge(ref, fields)
	})
	if err != nil || event != "" {
		return err
	}
	_, err = s.Cache.Do(ctx, "DEL", "fair_use:stage:"+uid)
	return err
}

// Channel updates only the two release hints.
func (s Store) Channel(ctx context.Context, c apix.Call, channel string, build *int) error {
	if c.Principal().Class != apix.AuthFirebaseUser {
		return docstore.ErrOwnerMismatch
	}
	return s.fence(ctx, c, c.Tenant(), true, func(tx *docstore.Tx) error {
		ref, err := docstore.Doc("users", c.Tenant())
		if err != nil {
			return err
		}
		return tx.Merge(ref, map[string]any{"dream_release_channel": channel, "dream_app_build": build})
	})
}

// Chunk writes a deterministic content-addressed report with observation-based TTL.
func (s Store) Chunk(ctx context.Context, c apix.Call, observed int64, payload []byte) error {
	if c.Principal().Class != apix.AuthFirebaseUser {
		return docstore.ErrOwnerMismatch
	}
	id := fmt.Sprintf("%d_%x", observed/43200000, sha256.Sum256(payload))
	return s.fence(ctx, c, c.Tenant(), true, func(tx *docstore.Tx) error {
		ref, err := docstore.Doc("users", c.Tenant(), "mobile_chunk_diagnostics", id)
		if err != nil {
			return err
		}
		return tx.Set(ref, map[string]any{"payload": payload, "expires_at": time.UnixMilli(observed).Add(30 * 24 * time.Hour)})
	})
}

// Prompts reads only the active public configuration fields.
func (s Store) Prompts(ctx context.Context, c apix.Call) ([]map[string]any, error) {
	if err := c.Err(); err != nil {
		return nil, err
	}
	rows, err := s.DB.ScanCollection(ctx, docstore.GroupScan{Collection: "desktop_prompts", Limit: 50,
		Filters: []docstore.Filter{{Field: "active", Operator: "==", Value: true}},
		Fields:  []string{"id", "type", "question", "options", "cta", "trigger", "max_per_day", "audience"}})
	if err != nil {
		return nil, err
	}
	out := make([]map[string]any, 0, len(rows))
	for _, row := range rows {
		if _, ok := row.Fields["id"]; !ok {
			row.Fields["id"] = path.Base(row.Path)
		}
		out = append(out, row.Fields)
	}
	return out, nil
}
