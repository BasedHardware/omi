package appstail

import (
	"context"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) plugin(ctx context.Context, c apix.Call, r request) (apix.Output, error) {
	d, err := p.Store.App(ctx, c, r.id)
	if err != nil {
		return apix.Output{}, err
	}
	allowed, err := p.Store.Available(ctx, c, d)
	if err != nil {
		return apix.Output{}, err
	}
	if r.op == "zapier" {
		if !allowed {
			return apix.Output{}, fail(401, "Invalid or expired Zapier setup credential")
		}
		return p.zapier(ctx, c, r.id, obj(d["external_integration"]))
	}
	enabled, err := p.Store.Enabled(ctx, c, r.id)
	if err != nil {
		return apix.Output{}, err
	}
	if !allowed || !enabled {
		return apix.Output{}, fail(403, "This backup app is no longer enabled")
	}
	conv, err := p.Store.TenantDoc(ctx, c, "conversations", r.conversation)
	if err != nil {
		return apix.Output{}, err
	}
	if conv == nil || conv["deleted"] == true || conv["discarded"] == true || conv["is_locked"] == true {
		return apix.Output{}, fail(404, "This conversation is not available for backup")
	}
	if r.op == "head" {
		return body(data{"authorized": true}), nil
	}
	if p.Media == nil {
		return apix.Output{}, unavailable()
	}
	manifest, err := p.Media.Audio(ctx, c, r.conversation, conv)
	return body(manifest), err
}

func (p Ports) zapier(ctx context.Context, c apix.Call, id string, ext data) (apix.Output, error) {
	scopes := c.Principal().Scopes
	if len(scopes) != 3 || scopes[0] == "" || !p.Plugins.Matches(id, scopes[1], ext) {
		return apix.Output{}, fail(401, "Invalid or expired Zapier setup credential")
	}
	expiry, err := time.Parse(time.RFC3339Nano, scopes[2])
	ttl := expiry.Sub(p.Clock.Now())
	if err != nil || ttl <= 0 {
		return apix.Output{}, fail(401, "Zapier setup credential expired")
	}
	fresh, err := p.Store.Claim(ctx, c, scopes[0], ttl)
	if err != nil {
		return apix.Output{}, fail(503, "Zapier exchange is unavailable")
	}
	if !fresh {
		return apix.Output{}, fail(401, "Zapier setup credential was already used")
	}
	token, err := p.Plugins.Connection(ctx, c)
	return apix.Output{Body: data{"token": token}, Header: map[string]string{"Cache-Control": "no-store"}}, err
}

const personality = "personality-emulation"

func (p Ports) profile(ctx context.Context, c apix.Call, handle string) (apix.Output, error) {
	profile, err := p.Social.Profile(ctx, c, handle)
	if err != nil {
		return apix.Output{}, err
	}
	result := data{"persona_id": nil, "persona_username": nil}
	for _, k := range []string{"name", "profile", "rest_id", "avatar", "desc", "friends", "sub_count", "id", "status"} {
		result[k] = profile[k]
	}
	rows, err := p.Store.Find(ctx, c, data{"uid": c.Tenant(), "category": personality, "capabilities": "persona"})
	if err == nil && len(rows) == 0 {
		rows, err = p.Store.Find(ctx, c, data{"category": personality, "twitter.username": handle})
	}
	if len(rows) > 0 {
		result["persona_id"] = rows[0]["id"]
		result["persona_username"] = rows[0]["username"]
	}
	return body(result), err
}

func (p Ports) twitter(ctx context.Context, c apix.Call, r request) (apix.Output, error) {
	if p.Social == nil {
		return apix.Output{}, unavailable()
	}
	if r.op == "profile" {
		return p.profile(ctx, c, r.handle)
	}
	if p.Identity == nil {
		return apix.Output{}, unavailable()
	}
	account, err := p.Identity.Account(ctx, c)
	if err != nil {
		return apix.Output{}, err
	}
	if account == nil {
		return apix.Output{}, fail(404, "User not found")
	}
	federated, err := p.Identity.Federated(ctx, c)
	if err != nil {
		return apix.Output{}, err
	}
	tweet, verified, err := p.Social.Tweet(ctx, c, r.username, r.handle)
	result := data{"tweet": tweet, "verified": verified, "persona_id": nil}
	if err != nil || !verified || (federated && r.persona == "") {
		return body(result), err
	}
	ch, err := p.link(ctx, c, r, federated)
	if err != nil {
		return apix.Output{}, err
	}
	// Claimed before the persona is written, so a name another account holds writes nothing.
	if !federated {
		claimed, claimErr := p.Store.Username(ctx, c, r.username)
		if claimErr != nil {
			return apix.Output{}, claimErr
		}
		if !claimed {
			return apix.Output{}, fail(409, "Username is already taken")
		}
	}
	if err = p.Store.Apply(ctx, c, ch); err != nil {
		return apix.Output{}, err
	}
	result["persona_id"] = ch.ID
	return body(result), p.Social.Memories(ctx, c, ch.ID, r.handle)
}

func (p Ports) link(ctx context.Context, c apix.Call, r request, federated bool) (Change, error) {
	ch := Change{Owner: c.Tenant(), ID: r.persona, Catalog: true}
	if federated {
		d, err := p.Store.App(ctx, c, ch.ID)
		if err != nil {
			return ch, err
		}
		if d == nil || !slices.Contains(list(d["capabilities"]), any("persona")) {
			return ch, fail(404, "Persona not found")
		}
		ch.Before = d
	} else {
		rows, err := p.Store.Find(ctx, c, data{"username": r.username, "category": personality, "twitter.username": r.handle})
		if err != nil {
			return ch, err
		}
		ch.ID = p.NewID()
		if len(rows) > 0 {
			ch.Before = rows[0]
			ch.ID = str(ch.Before, "id")
		}
	}
	if ch.Before != nil && ch.Before["uid"] != c.Tenant() {
		return ch, fail(403, "Not authorized")
	}
	profile, err := p.Social.Profile(ctx, c, r.handle)
	if err != nil {
		return ch, err
	}
	accounts := list(ch.Before["connected_accounts"])
	if !slices.Contains(accounts, any("twitter")) {
		accounts = append(slices.Clone(accounts), "twitter")
	}
	now := p.Clock.Now().UTC()
	d := data{"twitter": data{"username": profile["profile"], "avatar": profile["avatar"], "connected_at": now}, "connected_accounts": accounts}
	ch.Fields = d
	if federated {
		return ch, nil
	}
	if p.Prompts == nil {
		return ch, unavailable()
	}
	name := str(ch.Before, "name")
	if ch.Before == nil {
		name = str(profile, "name")
		d["id"], d["uid"], d["username"] = ch.ID, ch.Owner, r.username
		d["author"], d["name"], d["description"], d["image"] = name, name, profile["desc"], profile["avatar"]
		d["capabilities"], d["category"], d["created_at"] = []string{"persona"}, personality, now
	}
	d["approved"], d["status"], d["private"] = true, "approved", false
	d["persona_prompt"], err = p.Prompts.Persona(ctx, c, r.handle, name)
	return ch, err
}
