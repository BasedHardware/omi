package appsstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func notEnabled() *apix.Error {
	return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "App is not enabled for this user"}
}

// RequireRead checks the current installed app's action list independently of the key.
func (s *Store) RequireRead(ctx context.Context, c apix.Call, id, resource string) error {
	uid, err := tenant(c)
	if err != nil {
		return err
	}
	if c.Principal().Class != apix.AuthDevAPIKey || c.Principal().RateKey != id+":"+uid {
		return invalidAppKey()
	}
	ref, err := docstore.Doc(appsCollection, id)
	if err != nil {
		return err
	}
	var app map[string]any
	found, err := s.docs.ReadGlobal(ctx, ref, &app)
	if err != nil {
		return err
	}
	if !found || len(app) == 0 {
		return missingRegistration()
	}
	enabled, err := s.redis.Do(ctx, "SISMEMBER", "users:"+uid+":enabled_plugins", id)
	if err != nil {
		return signalsDown(err)
	}
	if enabled.Int == 0 {
		return notEnabled()
	}
	if ext, ok := app["external_integration"].(map[string]any); ok {
		if actions, ok := ext["actions"].([]any); ok {
			for _, item := range actions {
				if action, valid := item.(map[string]any); valid && action["action"] == "read_"+resource {
					return nil
				}
			}
		}
	}
	return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "App does not have the capability to read " + resource}
}

// DeletedSources checks all conversation references in a single tenant snapshot.
func (s *Store) DeletedSources(ctx context.Context, c apix.Call, ids []string) (map[string]bool, error) {
	if len(ids) == 0 {
		return map[string]bool{}, nil
	}
	for _, id := range ids {
		if !docstore.StorableID(id) {
			return nil, docstore.ErrPath
		}
	}
	var deleted docstore.DeletedSet
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var err error
		deleted, err = tx.DeletedConversations(ids)
		return err
	})
	return deleted, err
}
