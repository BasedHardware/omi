package appswrite

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"strings"
	"testing"
)

const (
	owner      = "uid-owner-771"
	alice      = "uid-alice-771"
	bob        = "uid-bob-771"
	enable     = "apps/enable?app_id=@"
	disable    = "apps/disable?app_id=@"
	submit     = "apps/review?app_id=@"
	reply      = "apps/@/review/reply"
	visibility = "apps/@/change-visibility?private="
)

func (b bench) number(t *testing.T, want int64, args ...string) {
	t.Helper()
	_, n, e := b.redis(args...)
	if e != nil || n != want {
		t.Fatalf("%v = %d, want %d, err %v", args, n, want, e)
	}
}

func TestInstall(t *testing.T) {
	b := open(t)
	b.seed(t, nil)
	counter := "plugins:" + b.id + ":installs"
	set := "users:" + alice + ":enabled_plugins"
	for range 2 {
		b.send(t, alice, "POST", enable, "", 200)
	}
	b.number(t, 1, "SISMEMBER", set, b.id)
	for _, key := range []string{counter, set} {
		b.number(t, -1, "TTL", key)
	}
	if b.cmd(t, "GET", counter) != "1" {
		t.Fatal("double counted")
	}
	b.send(t, alice, "POST", disable, "", 200)
	b.send(t, alice, "POST", disable, "", 404)
	b.number(t, 0, "SISMEMBER", set, b.id)
	b.send(t, owner, "POST", enable, "", 200)
	b.put(t, "testers/"+bob, data{"apps": []any{}})
	b.send(t, bob, "POST", enable, "", 200)
	if b.cmd(t, "GET", counter) != "0" {
		t.Fatal("counted owner or tester")
	}
	if _, found := b.read(t, "")["installs"]; found {
		t.Fatal("unexpected persisted installs")
	}
}

func TestAccessAndDisableAfterPrivate(t *testing.T) {
	b := open(t)
	b.seed(t, nil)
	b.send(t, alice, "POST", enable, "", 200)
	b.send(t, owner, "PATCH", visibility+"true", "", 200)
	b.send(t, alice, "POST", enable, "", 404)
	b.send(t, alice, "POST", disable, "", 200)
	b.number(t, 0, "SISMEMBER", "users:"+alice+":enabled_plugins", b.id)
	if b.cmd(t, "GET", "plugins:"+b.id+":installs") != "1" {
		t.Fatal("hidden apps do not decrement")
	}
	b.put(t, "testers/"+bob, data{})
	b.send(t, bob, "POST", enable, "", 200)
	b.send(t, bob, "POST", submit, `{"score":3}`, 403)
	b.db.Mark(t, owner, data{"wipe_status": "pending"})
	b.send(t, bob, "POST", enable, "", 404)
}

func TestInstallGuards(t *testing.T) {
	b := open(t)
	b.seed(t, data{"disabled": true})
	b.send(t, alice, "POST", enable, "", 400)
	b.seed(t, data{"is_paid": true})
	b.send(t, alice, "POST", enable, "", 403)
	b.cmd(t, "SET", "users:"+alice+":paid_apps:"+b.id, b.id, "EX", "60")
	b.send(t, alice, "POST", enable, "", 200)
	b.seed(t, data{"capabilities": []any{"external_integration"}})
	b.send(t, bob, "POST", enable, "", 422)
	b.seed(t, data{"capabilities": []any{"external_integration"}, "external_integration": data{"setup_completed_url": "https://example.invalid"}})
	b.send(t, bob, "POST", enable, "", 503)
	b.number(t, 0, "SISMEMBER", "users:"+bob+":enabled_plugins", b.id)
}

func TestReviews(t *testing.T) {
	b := open(t)
	b.seed(t, nil)
	reviewKey := "plugins:" + b.id + ":reviews"
	projection := "apps:projection:v2:" + b.id
	b.cmd(t, "SET", projection, "sentinel", "EX", "600")
	b.send(t, owner, "POST", submit, `{"score":5}`, 403)
	b.send(t, alice, "PATCH", "apps/@/review", `{"score":0}`, 404)
	b.send(t, owner, "PATCH", reply, `{"reviewer_uid":"uid-alice-771","response":"ok"}`, 404)
	b.send(t, alice, "POST", submit, `{"score":8,"username":"Ada","review":"Good","response":"spoof"}`, 200)
	first := b.read(t, "/reviews/"+alice)
	if first["score"] != 5.0 || first["response"] != "" {
		t.Fatal(first)
	}
	b.send(t, bob, "POST", submit, `{"score":-1}`, 200)
	b.send(t, bob, "PATCH", reply, `{"reviewer_uid":"uid-alice-771","response":"no"}`, 403)
	b.send(t, owner, "PATCH", reply, `{"reviewer_uid":"uid-alice-771","response":"Thanks"}`, 200)
	b.send(t, alice, "PATCH", "apps/@/review", `{"score":3.5}`, 200)
	last := b.read(t, "/reviews/"+alice)
	if last["rated_at"] != first["rated_at"] || last["username"] != "Ada" || last["response"] != "Thanks" || last["responded_at"] == nil || last["updated_at"] == nil {
		t.Fatal(last)
	}
	var reviews map[string]data
	if err := json.Unmarshal([]byte(b.cmd(t, "GET", reviewKey)), &reviews); err != nil {
		t.Fatal(err)
	}
	if len(reviews) != 2 || reviews[alice]["response"] != "Thanks" {
		t.Fatal(reviews)
	}
	if _, ttl, err := b.redis("TTL", reviewKey); err != nil || ttl <= 0 || ttl > 21600 {
		t.Fatalf("review copy TTL %d, err %v", ttl, err)
	}
	if b.cmd(t, "GET", projection) != "sentinel" {
		t.Fatal("review should replace mirror only")
	}
	b.send(t, alice, "POST", submit, `{"score":4}`, 200)
	again := b.read(t, "/reviews/"+alice)
	if again["response"] != "Thanks" || again["updated_at"] != nil {
		t.Fatal(again)
	}
}

// A missing review key is unknown, not empty: edits and replies read Firestore, and a new
// review rebuilds the full set instead of a blob holding only itself.
func TestReviewsSurviveAMissingKey(t *testing.T) {
	b := open(t)
	b.seed(t, nil)
	reviewKey := "plugins:" + b.id + ":reviews"
	b.send(t, alice, "POST", submit, `{"score":4,"review":"a"}`, 200)
	b.send(t, bob, "POST", submit, `{"score":2,"review":"b"}`, 200)
	b.cmd(t, "DEL", reviewKey)

	b.send(t, owner, "PATCH", reply, `{"reviewer_uid":"uid-alice-771","response":"Thanks"}`, 200)
	b.cmd(t, "DEL", reviewKey)
	b.send(t, alice, "PATCH", "apps/@/review", `{"score":5}`, 200)
	b.cmd(t, "DEL", reviewKey)
	b.send(t, "uid-carol-771", "POST", submit, `{"score":3}`, 200)

	var reviews map[string]data
	if err := json.Unmarshal([]byte(b.cmd(t, "GET", reviewKey)), &reviews); err != nil {
		t.Fatal(err)
	}
	if len(reviews) != 3 || reviews["uid-carol-771"] == nil || reviews[alice]["score"] != 5.0 || reviews[alice]["response"] != "Thanks" || reviews[bob] == nil {
		t.Fatal(reviews)
	}
	if _, ttl, err := b.redis("TTL", reviewKey); err != nil || ttl <= 0 || ttl > 21600 {
		t.Fatalf("review copy TTL %d, err %v", ttl, err)
	}
}

func TestOwnerAndKeys(t *testing.T) {
	b := open(t)
	b.seed(t, nil)
	b.send(t, alice, "PATCH", "apps/@", "app_data={}", 403)
	b.send(t, alice, "DELETE", "apps/@", "", 403)
	b.send(t, alice, "PATCH", visibility+"true", "", 403)
	b.send(t, alice, "POST", "apps/@/keys", "", 403)
	b.send(t, owner, "PATCH", "apps/@", `app_data={"id":"other","uid":"attacker","approved":false,"name":null,"description":"new"}`, 200)
	d := b.read(t, "")
	if d["uid"] != owner || d["id"] != b.id || d["name"] != "Example" || d["approved"] != true || d["description"] != "new" || b.db.Exists(t, "plugins_data/other") {
		t.Fatal(d)
	}
	key := b.send(t, owner, "POST", "apps/@/keys", "", 200)
	id := str(key, "id")
	raw := strings.TrimPrefix(str(key, "secret"), "sk_")
	doc := b.read(t, "/api_keys/"+id)
	hash := sha256.Sum256([]byte(raw))
	if len(id) != 26 || len(raw) != 32 || doc["secret"] != nil || doc["hashed"] != hex.EncodeToString(hash[:]) || doc["label"] != "sk_"+raw[:4]+"..."+raw[28:] {
		t.Fatal("incorrect key storage")
	}
	path := "apps/@/keys/" + id
	b.send(t, alice, "DELETE", path, "", 403)
	b.send(t, owner, "DELETE", path, "", 200)
	b.send(t, owner, "DELETE", path, "", 404)
	b.send(t, owner, "DELETE", "apps/@", "", 200)
	if b.db.Exists(t, "plugins_data/"+b.id) {
		t.Fatal("app still present")
	}
}

func TestCatalogInvalidation(t *testing.T) {
	b := open(t)
	b.seed(t, data{"private": true, "is_popular": true, "external_integration": data{"mcp_server_url": "https://example.invalid", "token": "stored"}})
	legacy := func(s string) string { return "cache:" + base64.StdEncoding.EncodeToString([]byte(s)) }
	keys := []string{"apps:projection:v2:" + b.id, "cache:public_approved_apps:v3:zlib", legacy("get_public_approved_apps_data:v2"), legacy("get_popular_apps_data:v2")}
	for _, k := range keys {
		b.cmd(t, "SET", k, "old", "EX", "600")
	}
	b.send(t, owner, "PATCH", visibility+"false", "", 200)
	d := b.read(t, "")
	if d["private"] != false || d["approved"] != false || d["status"] != "under-review" || d["id"] != b.id {
		t.Fatal("unexpected publication")
	}
	for _, k := range keys {
		b.number(t, 0, "EXISTS", k)
	}
	b.send(t, owner, "PATCH", "apps/@", `app_data={"external_integration":null}`, 200)
	if obj(b.read(t, "")["external_integration"])["token"] != "stored" {
		t.Fatal("lost stored MCP connection")
	}
	b.send(t, alice, "POST", enable, "", 404)
}

func TestCreateAndPersona(t *testing.T) {
	b := open(t)
	result := b.send(t, alice, "POST", "apps", `app_data={"name":" App ","description":"test","category":"other","private":true,"capabilities":["chat"],"uid":"other","approved":true}`, 200)
	b.id = str(result, "app_id")
	d := b.read(t, "")
	if len(b.id) != 26 || d["name"] != "App" || d["uid"] != alice || d["private"] != true || d["approved"] != false || d["status"] != "under-review" || d["image"] != "offline://"+b.id {
		t.Fatal(d)
	}
	b.send(t, alice, "PATCH", visibility+"false", "", 200)
	b.send(t, bob, "POST", enable, "", 200)
	clone := b.send(t, alice, "POST", "personas", `persona_data={"name":"Ada Lovelace"}`, 200)
	b.id = str(clone, "app_id")
	username := str(clone, "username")
	if username == "" || b.cmd(t, "GET", "username:"+username+":uid") != alice {
		t.Fatal(clone)
	}
	b.number(t, 1, "SISMEMBER", "uid:"+alice+":usernames", username)
	b.send(t, bob, "PATCH", "personas/@", "persona_data={}", 403)
	b.send(t, alice, "PATCH", "personas/@", `persona_data={"name":"Ada","username":null,"connected_accounts":null}`, 200)
	d = b.read(t, "")
	if d["username"] != username || !has(d["connected_accounts"], "omi") || d["description"] != "Ada" {
		t.Fatal(d)
	}
	for range 2 {
		existing := b.send(t, alice, "POST", "user/persona", "", 200)
		if existing["id"] != b.id {
			t.Fatal(existing)
		}
	}
	fresh := b.send(t, bob, "POST", "user/persona", "", 200)
	if fresh["private"] != true || fresh["uid"] != bob {
		t.Fatal(fresh)
	}
}

func TestValidation(t *testing.T) {
	b := open(t)
	b.seed(t, nil)
	for _, tc := range []struct{ method, path, body string }{
		{"POST", "apps/enable", ""}, {"POST", submit, "{"}, {"POST", submit, `{"score":"oops"}`}, {"POST", submit, `{}`},
		{"PATCH", reply, `{"reviewer_uid":"","response":"ok"}`}, {"PATCH", reply, `{"reviewer_uid":"x","response":" "}`},
		{"PATCH", visibility + "maybe", ""}, {"POST", "apps", "{}"}, {"PATCH", "apps/@", "app_data=not-json"},
		{"POST", "apps", `app_data={"description":"d","category":"x","capabilities":[],"is_paid":true,"price":-1}`},
		{"POST", "apps", `app_data={"description":"d","category":"x","capabilities":[],"external_integration":{"triggers_on":"x"}}`},
		{"PATCH", "apps/@", `app_data={"capabilities":[1]}`},
	} {
		b.send(t, owner, tc.method, tc.path, tc.body, 422)
	}
}

func TestMCPToolPublication(t *testing.T) {
	b := open(t)
	app := data{"status": "approved", "external_integration": data{"mcp_server_url": "https://example.invalid/mcp"}}
	b.seed(t, app)
	check := func(body string, approved bool, status string) {
		t.Helper()
		b.send(t, owner, "PATCH", "apps/@", "app_data="+body, 200)
		if d := b.read(t, ""); d["approved"] != approved || d["status"] != status {
			t.Errorf("publication after %s: %v", body, d)
		}
	}
	check(`{"chat_tools":[]}`, true, "approved")
	app["chat_tools"] = []data{{"name": "events", "description": "Read", "endpoint": "/events", "parameters": `{"type":"object","properties":{}}`}}
	b.seed(t, app)
	check(`{"description":"Updated"}`, true, "approved")
	const echo = `{"chat_tools":[{"name":"events","description":"Read","endpoint":"/events","method":"POST","parameters":{"properties":{},"type":"object"}}]}`
	check(echo, true, "approved")
	check(strings.Replace(echo, "Read", "Read upcoming", 1), false, "under-review")
}
