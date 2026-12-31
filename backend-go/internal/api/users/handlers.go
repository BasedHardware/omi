// Package users applies profile and consent rules before invoking the owner store.
package users

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/users/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) write(ctx context.Context, call apix.Call, patch Patch) (answer, error) {
	if err := p.Store.Write(ctx, call, patch); err != nil {
		return nil, err
	}
	return answer{"status": "ok", "message": nil}, nil
}

func (p Ports) setLanguage(ctx context.Context, call apix.Call, patch Patch) (answer, error) {
	if patch.Language != "multi" && !*patch.Single {
		settings, err := p.Store.Read(ctx, call)
		if err != nil {
			return nil, err
		}
		patch.Single = &settings.Preferences.Single
	}
	// Python merges the language first, then updates the nested preference.
	if err := p.Store.Write(ctx, call, Patch{Language: patch.Language}); err != nil {
		return nil, err
	}
	result, err := p.write(ctx, call, Patch{Single: patch.Single})
	if err != nil {
		return nil, err
	}
	result["single_language_mode"] = *patch.Single
	return result, nil
}

func catalog(context.Context, apix.Call, struct{}) (answer, error) {
	options := rules.Catalog()
	items := make([]map[string]string, 0, len(options))
	for _, item := range options {
		items = append(items, map[string]string{"code": item[0], "name": item[1]})
	}
	return answer{"languages": items}, nil
}
