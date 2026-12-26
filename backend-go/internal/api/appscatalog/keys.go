package appscatalog

import (
	"context"
	"crypto/sha256"
	"encoding/base32"
	"encoding/hex"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// KeyStore handles app-scoped developer keys, separate from user MCP keys.
type KeyStore interface {
	AvailableApp(context.Context, apix.Call, string) (map[string]any, error)
	AppKeys(context.Context, apix.Call, string) ([]map[string]any, error)
	CreateAppKey(context.Context, apix.Call, string, string, map[string]any) error
	RevokeAppKey(context.Context, apix.Call, string, string) (bool, error)
}

type keyResponse struct {
	ID      string  `json:"id"`
	Label   string  `json:"label"`
	Created *string `json:"created_at"`
	Secret  *string `json:"secret"`
}

// KeyUnit uses 16 random bytes for the credential and ten independent bytes for the ULID.
func KeyUnit(store KeyStore, c clock.Clock, random func([]byte) (int, error)) apix.Unit {
	read := policy(true, apix.EffectReadWithCache)
	read.AuthActivity = apix.AuthWithActivityHooks
	write := read
	write.Effect = apix.EffectMutation
	const path = "/v1/apps/{app_id}/keys"
	return apix.Unit{Name: "app-keys", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "GET", Pattern: path, Policy: read, Handle: keyOwner(store, "view", listKeys(store))},
		{Method: "POST", Pattern: path, Policy: write, Handle: keyOwner(store, "create", createKey(store, c, random))},
		{Method: "DELETE", Pattern: path + "/{key_id}", Policy: write, Handle: keyOwner(store, "delete", revokeKey(store))},
	}}
}

func keyID(now time.Time, entropy []byte) string {
	const alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
	var prefix [10]byte
	ms := now.UnixMilli()
	for i := range prefix {
		prefix[9-i] = alphabet[ms&31]
		ms >>= 5
	}
	return string(prefix[:]) + base32.NewEncoding(alphabet).EncodeToString(entropy)
}

func keyOwner(store KeyStore, verb string, fn apix.HandlerFunc) apix.HandlerFunc {
	return func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
		row, err := store.AvailableApp(ctx, call, in.Path("app_id"))
		if err != nil {
			return apix.Output{}, refused(err)
		}
		if row == nil {
			return apix.Output{}, notFound()
		}
		if row["uid"] != call.Tenant() {
			return apix.Output{}, refusal(403, apix.ReasonInvalidRequest, "You are not authorized to "+verb+" API keys for this app")
		}
		return fn(ctx, call, in)
	}
}

func listKeys(store KeyStore) apix.HandlerFunc {
	return func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
		rows, err := store.AppKeys(ctx, call, in.Path("app_id"))
		if err != nil {
			return apix.Output{}, err
		}
		keys := make([]keyResponse, 0, len(rows))
		for _, row := range rows {
			r := reader{fields: row}
			k := keyResponse{ID: r.text("id"), Label: r.text("label"), Created: stamp(r.stamp("created_at"))}
			if r.bad {
				return apix.Output{}, internalRefusal(ReasonRecordMalformed)
			}
			keys = append(keys, k)
		}
		return apix.Output{Body: keys}, nil
	}
}
func createKey(store KeyStore, c clock.Clock, random func([]byte) (int, error)) apix.HandlerFunc {
	return func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
		var b [26]byte
		if n, err := random(b[:]); err != nil || n != len(b) {
			return apix.Output{}, internalRefusal(ReasonRecordMalformed)
		}
		now := c.Now().UTC().Truncate(time.Microsecond)
		id := keyID(now, b[16:])
		raw := hex.EncodeToString(b[:16])
		digest := sha256.Sum256([]byte(raw))
		label := "sk_" + raw[:4] + "..." + raw[28:]
		err := store.CreateAppKey(ctx, call, in.Path("app_id"), id, map[string]any{"id": id, "label": label, "created_at": now, "hashed": hex.EncodeToString(digest[:])})
		if err != nil {
			return apix.Output{}, err
		}

		return apix.Output{Body: keyResponse{ID: id, Label: label, Created: stamp(&rules.Stamp{At: now}), Secret: new("sk_" + raw)}}, nil
	}
}
func revokeKey(store KeyStore) apix.HandlerFunc {
	return func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
		ok, err := store.RevokeAppKey(ctx, call, in.Path("app_id"), in.Path("key_id"))
		if err != nil {
			return apix.Output{}, err
		}
		if !ok {
			return apix.Output{}, refusal(404, ReasonAppNotFound, "API key not found")
		}
		return apix.Output{Body: map[string]string{"status": "ok", "message": "API key deleted"}}, nil
	}
}

// DetailFacts evaluates availability before Python validates an app model.
func DetailFacts(row map[string]any, uid string) (rules.Facts, error) {
	f := rules.Facts{Private: present(row["private"]), Approved: present(row["approved"])}
	if owner, ok := row["uid"].(string); ok {
		f.Owner = owner
	}
	if ext, ok := row["external_integration"].(map[string]any); ok {
		f.MCP = present(ext["mcp_server_url"])
	}
	if _, ok := row["private"]; !ok && uid != f.Owner && (!f.MCP || f.Approved) {
		return f, internalRefusal(ReasonRecordMalformed)
	}
	return f, nil
}
