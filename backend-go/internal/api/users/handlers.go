// Package users applies profile and consent rules before invoking the owner store.
package users

import (
	"context"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/users/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const locationPurpose = "chat_city_context"

func providers() []string { return []string{"Google Maps", "the configured AI chat provider"} }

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
	result, err := p.write(ctx, call, patch)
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

func (p Ports) getConsent(s Settings, _ string) (answer, error) {
	return consentAnswer(s.Consent, p.Clock.Now()), nil
}

func (p Ports) setConsent(ctx context.Context, call apix.Call, enabled bool) (answer, error) {
	now := p.Clock.Now().UTC().Truncate(time.Microsecond)
	value := Consent{Status: "revoked", Purpose: locationPurpose, Providers: providers(), GrantedAt: now, ExpiresAt: now, RevokedAt: &now}
	if enabled {
		value.Status = "granted"
		value.ExpiresAt = now.Add(30 * 24 * time.Hour)
		value.RevokedAt = nil
	}
	if err := p.Store.Write(ctx, call, Patch{Consent: &value}); err != nil {
		return nil, err
	}
	return consentAnswer(value, now), nil
}

func consentAnswer(c Consent, now time.Time) answer {
	active := c.Status == "granted" && c.RevokedAt == nil && c.Purpose == locationPurpose &&
		slices.Equal(c.Providers, providers()) && !c.GrantedAt.IsZero() && !c.GrantedAt.After(now) && c.ExpiresAt.After(now)
	var expiry *time.Time
	if active {
		expiry = &c.ExpiresAt
	}
	return answer{"enabled": active, "purpose": locationPurpose, "disclosed_providers": providers(), "expires_at": expiry}
}
