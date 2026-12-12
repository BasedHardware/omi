package appstail

import (
	"context"
	"fmt"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func redact(v any) {
	switch d := v.(type) {
	case data:
		for _, k := range []string{"mcp_oauth_tokens", "oauth_tokens", "client_secret", "oauth_client_secret", "mcp_oauth_client_secret", "access_token", "oauth_access_token", "refresh_token", "oauth_refresh_token", "code_verifier", "pkce_verifier", "pkce_code_verifier"} {
			delete(d, k)
		}
		for _, child := range d {
			redact(child)
		}
	case []any:
		for _, child := range d {
			redact(child)
		}
	}
}

func (p Ports) records(ctx context.Context, c apix.Call, r request) (apix.Output, error) {
	filters := data{"approved": false, "private": false}
	switch r.op {
	case "mine":
		filters = data{"uid": c.Tenant(), "capabilities": "persona"}
	case "personas":
		filters = data{"username": r.persona}
	}
	rows, err := p.Store.Find(ctx, c, filters)
	if err != nil {
		return apix.Output{}, err
	}
	if len(rows) == 0 && r.op != "pending" {
		return apix.Output{}, fail(404, "Persona not found")
	}
	for i, row := range rows {
		redact(row)
		if r.op == "pending" {
			rows[i] = pending(row)
		} else {
			rows[i] = persona(row, r.op == "personas")
		}
	}
	if r.op == "mine" {
		d := rows[0]
		for _, key := range []string{"id", "name", "category", "author", "image", "description"} {
			if !isString(d[key]) {
				return apix.Output{}, fail(404, "Persona not found")
			}
		}
		return body(d), nil
	}
	return body(rows), nil
}

func (p Ports) summary(ctx context.Context, c apix.Call, r request) (apix.Output, error) {
	ids, changed, err := p.Store.Summary(ctx, c, r.op, r.id)
	if err != nil {
		return apix.Output{}, err
	}
	if r.op == "summaries" {
		return body(data{"app_ids": ids}), nil
	}
	action := "added to"
	if !changed {
		action = "already exists in"
	}
	if r.op == "exclude" {
		if !changed {
			return apix.Output{}, fail(404, "App "+r.id+" not found in conversation summary apps")
		}
		action = "removed from"
	}
	return body(data{"status": "ok", "message": fmt.Sprintf("App %s %s conversation summary apps", r.id, action)}), nil
}

func (p Ports) existing(ctx context.Context, c apix.Call, r request) (apix.Output, error) {
	if r.op == "deletePersona" {
		r.id = r.persona
	}
	d, err := p.Store.App(ctx, c, r.id)
	if err != nil {
		return apix.Output{}, err
	}
	if d == nil {
		if r.op == "deletePersona" {
			return apix.Output{}, fail(404, "Persona not found")
		}
		return apix.Output{}, fail(404, "App not found")
	}
	change := Change{ID: r.id, Owner: str(d, "uid"), Before: d, Catalog: true}
	switch r.op {
	case "keys":
		allowed, e := p.Store.Available(ctx, c, d)
		if e != nil {
			return apix.Output{}, e
		}
		if !allowed {
			return apix.Output{}, fail(404, "App not found")
		}
		if change.Owner != c.Tenant() {
			return apix.Output{}, fail(403, "You are not authorized to view API keys for this app")
		}
		keys, e := p.Store.Keys(ctx, c, r.id)
		return body(keys), e
	case "authorize", "refresh":
		if change.Owner != c.Tenant() {
			return apix.Output{}, fail(403, "Not authorized")
		}
		return p.reconnect(ctx, c, r, change)
	case "popular":
		change.Fields = data{"is_popular": r.value}
	case "deletePersona":
		if !slices.Contains(list(d["capabilities"]), any("persona")) {
			return apix.Output{}, fail(404, "Persona not found")
		}
	case "approve", "reject":
		return p.moderate(ctx, c, r, change)
	default:
		return apix.Output{}, fail(404, "App not found")
	}
	return ok(), p.Store.Apply(ctx, c, change)
}

func (p Ports) moderate(ctx context.Context, c apix.Call, r request, ch Change) (apix.Output, error) {
	if p.Notify == nil {
		return apix.Output{}, unavailable()
	}
	approved := r.op == "approve"
	status, title, suffix := "rejected", "App Rejected 😔", " has been rejected. Please make the necessary changes and resubmit for approval."
	if approved {
		status, title, suffix = "approved", "App Approved 🎉", " has been approved and is now available for everyone to use 🥳"
	}
	ch.Fields = data{"approved": approved, "status": status}
	if err := p.Store.Apply(ctx, c, ch); err != nil {
		return apix.Output{}, err
	}
	return ok(), p.Notify(ctx, c, r.uid, title, "Your app "+str(ch.Before, "name")+suffix)
}

func (p Ports) migrate(ctx context.Context, c apix.Call, r request) (apix.Output, error) {
	if r.uid == c.Tenant() {
		return apix.Output{}, fail(400, "Source identity must differ from the authenticated identity")
	}
	token := str(r.fields, "source_token")
	if r.uid == "" || token == "" || p.Identity == nil || !p.Identity.Anonymous(ctx, c, r.uid, token) {
		return apix.Output{}, fail(403, "Source identity is not eligible for migration")
	}
	rows, err := p.Store.Find(ctx, c, data{"uid": r.uid})
	if err != nil {
		return apix.Output{}, err
	}
	for _, row := range rows {
		ch := Change{ID: str(row, "doc_id"), Owner: r.uid, Before: row, Fields: data{"uid": c.Tenant()}, Catalog: true}
		delete(row, "doc_id")
		if err = p.Store.Apply(ctx, c, ch); err != nil {
			return apix.Output{}, err
		}
	}
	return body(data{"status": "ok", "message": "Migration started"}), p.Identity.Migrated(ctx, c, r.uid)
}
