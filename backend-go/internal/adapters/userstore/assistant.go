package userstore

import (
	"context"
	"maps"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Assistant reads or transactionally updates the assistant settings.
func (s *Store) Assistant(ctx context.Context, call apix.Call, patch map[string]any) (map[string]any, error) {
	if patch == nil {
		var fields map[string]any
		err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
			_, readErr := tx.Get(nil, &fields)
			return readErr
		})
		result := assistantSettings(fields)
		if channel := fields["update_channel"]; channel != nil {
			result["update_channel"] = channel
		}
		return result, err
	}
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, err
	}
	var result map[string]any
	apply := func(tx *docstore.Tx) error {
		var fields map[string]any
		if _, readErr := tx.Get(ref, &fields); readErr != nil {
			return readErr
		}
		result, err = applyAssistant(tx, ref, fields, patch)
		return err
	}
	err = s.docs.Fenced(ctx, call, owner, apply)
	return result, err
}

func assistantSettings(fields map[string]any) map[string]any {
	result, ok := fields["assistant_settings"].(map[string]any)
	if !ok || result == nil {
		result = make(map[string]any)
	}
	return result
}

func applyAssistant(tx *docstore.Tx, ref docstore.Ref, fields, patch map[string]any) (map[string]any, error) {
	result := assistantSettings(fields)
	for key, value := range patch {
		if key == "update_channel" {
			continue
		}
		prior, priorOK := result[key].(map[string]any)
		next, nextOK := value.(map[string]any)
		if priorOK && nextOK && prior != nil {
			maps.Copy(prior, next)
		} else {
			result[key] = value
		}
	}
	updates := map[string]any{"assistant_settings": result}
	channel := patch["update_channel"]
	if channel != nil {
		updates["update_channel"] = channel
	}
	if err := tx.Update(ref, updates); err != nil {
		return nil, err
	}
	if channel != nil {
		result = maps.Clone(result)
		result["update_channel"] = channel
	}
	return result, nil
}
