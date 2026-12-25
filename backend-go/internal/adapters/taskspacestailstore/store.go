// Package taskspacestailstore owns the fenced Firestore and Redis operations of taskspacestail.
package taskspacestailstore

import (
	"context"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/taskspacestail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Store shares the process clients and injected clock.
type Store struct {
	Docs  *docstore.Store
	Redis *redisx.Client
	Clock clock.Clock
}

// Default sets the user's preferred task provider.
func (s Store) Default(ctx context.Context, c apix.Call, app string) error {
	ref, err := docstore.Doc("users", c.Tenant())
	if err != nil {
		return err
	}
	return s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		return tx.Merge(ref, map[string]any{"default_task_integration": app})
	})
}

func integration(owner, app string) (docstore.Ref, error) {
	return docstore.Doc("users", owner, "task_integrations", app)
}

// Save merges connection fields for the authenticated owner.
func (s Store) Save(ctx context.Context, c apix.Call, app string, v api.Integration) error {
	return s.save(ctx, c, app, v)
}

func (s Store) save(ctx context.Context, live docstore.Live, app string, v api.Integration) error {
	ref, err := integration(live.Tenant(), app)
	if err != nil {
		return err
	}
	now := s.Clock.Now().UTC()
	return s.Docs.Fenced(ctx, live, live.Tenant(), func(tx *docstore.Tx) error {
		var prev map[string]any
		exists, err := tx.Get(ref, &prev)
		if err != nil {
			return err
		}
		fields := map[string]any{"updated_at": now, "connected": v.Connected}
		for key, value := range v.Fields {
			fields[key] = value
		}
		if !exists {
			fields["created_at"] = now
			return tx.Set(ref, fields)
		}
		for _, key := range v.Clear {
			fields[key] = docstore.DeleteField
		}
		return tx.Update(ref, fields)
	})
}

// Read loads a provider connection under the owner's deletion fence.
func (s Store) Read(ctx context.Context, c apix.Call, app string) (api.Integration, bool, error) {
	ref, err := integration(c.Tenant(), app)
	if err != nil {
		return api.Integration{}, false, err
	}
	var data map[string]any
	var found bool
	err = s.Docs.FencedRead(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		var e error
		found, e = tx.Get(ref, &data)
		return e
	})
	v := api.Integration{Connected: data["connected"] == true, Fields: map[string]string{}}
	for k, x := range data {
		if value, ok := x.(string); ok {
			v.Fields[k] = value
		}
	}
	return v, found, err
}

// Delete removes the connection and any matching default atomically.
func (s Store) Delete(ctx context.Context, c apix.Call, app string) (bool, error) {
	ref, err := integration(c.Tenant(), app)
	if err != nil {
		return false, err
	}
	user, err := docstore.Doc("users", c.Tenant())
	if err != nil {
		return false, err
	}
	var found bool
	err = s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		var old, profile map[string]any
		var e error
		found, e = tx.Get(ref, &old)
		if e != nil || !found {
			return e
		}
		if _, e = tx.Get(user, &profile); e != nil {
			return e
		}
		if e = tx.Delete(ref); e != nil {
			return e
		}
		if profile["default_task_integration"] == app {
			return tx.Update(user, map[string]any{"default_task_integration": docstore.DeleteField})
		}
		return nil
	})
	return found, err
}

// Start inspects or claims a 2025 generation under the same deletion fence.
func (s Store) Start(ctx context.Context, c apix.Call, claim bool) (string, error) {
	ref, err := docstore.Doc("users", c.Tenant(), "wrapped", "2025")
	if err != nil {
		return "", err
	}
	run := s.Docs.FencedRead
	if claim {
		run = s.Docs.Fenced
	}
	now := s.Clock.Now().UTC()
	var state string
	err = run(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		var prev map[string]any
		if _, e := tx.Get(ref, &prev); e != nil {
			return e
		}
		var known bool
		state, known = prev["status"].(string)
		if !known {
			state = ""
		}
		if state == "done" {
			return nil
		}
		if state == "processing" {
			heartbeat, valid := prev["updated_at"].(time.Time)
			if valid && now.Sub(heartbeat) <= 15*time.Minute {
				return nil
			}
			state = "stuck"
		}
		if !claim {
			return nil
		}
		doc := map[string]any{"year": 2025, "status": "processing", "started_at": now, "updated_at": now, "completed_at": nil, "result": nil, "error": nil, "schema_version": 1}
		if state == "stuck" || state == "error" {
			doc["progress"] = nil
		}
		return tx.Set(ref, doc)
	})
	return state, err
}
