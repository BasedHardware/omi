package appswrite

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"maps"
	"math/big"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func ulid(now time.Time) string {
	var raw [16]byte
	binary.BigEndian.PutUint64(raw[:8], uint64(now.UnixMilli())<<16)
	rand.Read(raw[6:])
	n := new(big.Int).SetBytes(raw[:])
	var out [26]byte
	for i := 25; i >= 0; i-- {
		out[i] = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"[n.Uint64()&31]
		n.Rsh(n, 5)
	}
	return string(out[:])
}

func (a action) keyChange() (data, error) {
	if a.op == "revoke" {
		found, err := a.Key(a.id, a.key, a.app, nil)
		if err != nil {
			return nil, err
		}
		if !found {
			return nil, refuse(404, "API key not found")
		}
		return data{"status": "ok", "message": "API key deleted"}, nil
	}
	var b [16]byte
	rand.Read(b[:])
	raw := hex.EncodeToString(b[:])
	digest := sha256.Sum256([]byte(raw))
	id := ulid(a.now)
	label := "sk_" + raw[:4] + "..." + raw[28:]
	_, err := a.Key(a.id, id, a.app, data{"id": id, "hashed": hex.EncodeToString(digest[:]), "label": label, "created_at": a.now})
	if err != nil {
		return nil, err
	}
	return data{"id": id, "secret": "sk_" + raw, "label": label, "created_at": a.now}, nil
}

func (a action) create(ctx context.Context, c apix.Call) (data, error) {
	if a.op == "defaultPersona" {
		existing, err := a.Persona()
		if err != nil {
			return nil, err
		}
		if usable(existing) && existing["uid"] == a.uid {
			return personaView(existing), nil
		}
	}
	a.id = ulid(a.now)
	d := a.body
	d["id"], d["uid"], d["created_at"] = a.id, a.uid, a.now
	d["name"] = strings.TrimSpace(str(d, "name"))
	pending(d)
	if err := a.author(ctx, c); err != nil {
		return nil, err
	}
	if a.op != "create" {
		if err := a.clone(ctx, c); err != nil {
			return nil, err
		}
	} else {
		d["is_paid"] = d["is_paid"] == true
		if err := a.integration(ctx, c); err != nil {
			return nil, err
		}
	}
	if a.file != nil {
		logo, err := a.Media.Logo(ctx, c, a.id, "", a.file)
		if err != nil {
			return nil, err
		}
		d["image"] = logo
	}
	if err := a.Create(a.id, d); err != nil {
		return nil, err
	}
	switch a.op {
	case "defaultPersona":
		return personaView(d), nil
	case "persona":
		return data{"status": "ok", "app_id": a.id, "username": d["username"]}, nil
	default:
		return data{"status": "ok", "app_id": a.id}, a.bill(ctx, c)
	}
}

func pending(d data) { d["approved"], d["status"] = false, "under-review" }

func personaView(d data) data {
	result := data{}
	for key := range strings.FieldsSeq("id uid name username author email description image private approved category status capabilities connected_accounts persona_prompt created_at updated_at") {
		if v, ok := d[key]; ok {
			result[key] = v
		}
	}
	return result
}

func (a action) author(ctx context.Context, c apix.Call) error {
	d := a.body
	if a.op == "create" && (str(d, "author") != "" || str(d, "email") != "") {
		if d["author"] == nil {
			return invalid("author")
		}
		return nil
	}
	name, email, err := a.Media.Profile(ctx, c)
	if err != nil {
		return err
	}
	if a.op == "create" && name == "" {
		name, _, _ = strings.Cut(email, "@")
		if name == "" {
			name = "Anonymous"
		}
	}
	d["author"], d["email"] = name, email
	if email == "" && a.op != "defaultPersona" {
		d["email"] = nil
	}
	return nil
}

func (a action) clone(ctx context.Context, c apix.Call) error {
	d := a.body
	d["category"], d["capabilities"] = "personality-emulation", []any{"persona"}
	if d["connected_accounts"] == nil {
		d["connected_accounts"] = []any{"omi"}
	}
	if a.op == "defaultPersona" {
		name := str(d, "author")
		d["name"], d["private"], d["image"] = name, true, ""
		if name == "" {
			name = "my"
			d["name"] = "My Persona"
		}
		d["description"] = "This is " + name + " personal AI clone."
	}
	base := str(d, "username")
	generate := base == ""
	if generate {
		base = strings.ToLower(strings.ReplaceAll(str(d, "name"), " ", ""))
	}
	username, err := a.Username(base, generate)
	if err != nil {
		return err
	}
	if username == "" {
		return refuse(409, "Username is already taken")
	}
	d["username"] = username
	prompt, desc, err := a.Media.Generate(ctx, c, d, true, a.op == "persona")
	if err != nil {
		return err
	}
	d["persona_prompt"] = prompt
	if a.op == "persona" {
		d["description"] = desc
	}
	return nil
}

func (a action) bill(ctx context.Context, c apix.Call) error {
	price, numeric := a.body["price"].(float64)
	if a.body["is_paid"] == true && a.body["payment_plan"] == "monthly_recurring" && numeric && price > 0 && a.app["price"] != price {
		return a.Billing.PaymentLink(ctx, c, a.id, a.body, a.app)
	}
	return nil
}

func (a action) update(ctx context.Context, c apix.Call) (data, error) {
	d := a.body
	if e := a.updateImage(ctx, c); e != nil {
		return nil, e
	}
	if a.op == "editPersona" {
		if err := a.editClone(ctx, c); err != nil {
			return nil, err
		}
	}
	a.publication()
	if a.op == "update" {
		if err := a.integration(ctx, c); err != nil {
			return nil, err
		}
		if err := a.reenable(ctx, c); err != nil {
			return nil, err
		}
	}
	approved := a.app["approved"] == true && (a.op == "visibility" || a.app["private"] != true)
	_, visibility := d["private"]
	popular := mcp(a.app) && a.app["is_popular"] == true && (visibility || d["approved"] != nil)
	if a.op == "editPersona" {
		popular = popular && approved && d["approved"] != nil
	}
	if err := a.Change(a.id, a.app, d, approved, popular); err != nil {
		return nil, err
	}
	if a.op == "editPersona" {
		name := a.app["username"]
		if d["username"] != nil {
			name = d["username"]
		}
		return data{"status": "ok", "app_id": a.id, "username": name}, nil
	}
	if a.op == "update" {
		return ok(), a.bill(ctx, c)
	}
	return ok(), nil
}

func (a action) publication() {
	d := a.body
	if !mcp(a.app) {
		if mcp(d) {
			pending(d)
		}
		return
	}
	delete(d, "external_integration")
	private := d["private"]
	if private == nil {
		delete(d, "private")
		private = a.app["private"]
	}
	if private != true && (a.app["private"] == true || toolsChanged(a.app, d)) {
		pending(d)
	}
}

func toolsChanged(old, d data) bool {
	tools, ok := d["chat_tools"]
	if !ok {
		return false
	}
	x, err := json.Marshal(toolModels(tools))
	y, other := json.Marshal(toolModels(old["chat_tools"]))
	return err != nil || other != nil || string(x) != string(y)
}

// Compare the wire model without changing the fields written by the PATCH.
func toolModels(v any) []data {
	tools := list(v)
	rows := make([]data, len(tools))
	for i, raw := range tools {
		tool := obj(raw)
		row := data{
			"name": nil, "description": nil, "endpoint": nil, "method": "POST",
			"parameters": nil, "auth_required": true, "status_message": nil,
			"is_mcp": false, "transport": "streamable_http",
		}
		for key := range row {
			if value, ok := tool[key]; ok {
				row[key] = value
			}
		}
		if schema, ok := row["parameters"].(string); ok {
			var params data
			if err := json.Unmarshal([]byte(schema), &params); err != nil {
				params = nil
			}
			row["parameters"] = params
		}
		rows[i] = row
	}
	return rows
}

func (a action) editClone(ctx context.Context, c apix.Call) error {
	d := a.body
	if name := str(d, "username"); name != "" && name != a.app["username"] {
		claimed, err := a.Username(name, false)
		if err != nil {
			return err
		}
		if claimed == "" {
			return refuse(409, "Username is already taken")
		}
	}
	_, supplied := d["description"]
	describe := str(d, "name") != "" && d["name"] != a.app["name"] && !supplied
	prompt := has(d["connected_accounts"], "omi") && !has(a.app["connected_accounts"], "omi")
	if !describe && !prompt {
		return nil
	}
	merged := maps.Clone(a.app)
	maps.Copy(merged, d)
	text, desc, err := a.Media.Generate(ctx, c, merged, prompt, describe)
	if prompt {
		d["persona_prompt"] = text
	}
	if describe {
		d["description"] = desc
	}
	return err
}

func (a action) reenable(ctx context.Context, c apix.Call) error {
	if a.body["disabled"] != false || a.app["disabled"] != true {
		return nil
	}
	if err := a.Integrations.Reenable(ctx, c, a.id, a.app, a.body); err != nil {
		return err
	}
	if _, ok := a.body["disabled_reason"]; !ok {
		a.body["disabled_reason"] = ""
	}
	a.body["disabled_error"], a.body["disabled_at"], a.body["disabled_failure_duration_hours"] = "", "", 0
	return nil
}

func (a action) updateImage(ctx context.Context, c apix.Call) error {
	d := a.body
	if a.op != "visibility" {
		d["id"], d["updated_at"] = a.id, a.now
		if a.file != nil {
			logo, err := a.Media.Logo(ctx, c, a.id, str(a.app, "image"), a.file)
			if err != nil {
				return err
			}
			d["image"] = logo
		}
	}
	return nil
}
