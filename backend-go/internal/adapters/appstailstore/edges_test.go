package appstailstore_test

import (
	"testing"
	"time"
)

func TestCallbackDenials(t *testing.T) {
	b := open(t)
	b.seed(t, "plugins_data/noauth", data{"uid": actor})
	for _, tc := range []struct {
		name, subject string
		code          int
		message       string
	}{
		{"broken", "{", 400, "Invalid or expired"},
		{"empty", `{"app_id":"a","uid":false}`, 400, "Invalid or expired"},
		{"missing", `{"app_id":"missing","uid":"fixture-actor"}`, 404, "App not found"},
		{"wrong", `{"app_id":"noauth","uid":"another"}`, 403, "does not match"},
		{"incomplete", `{"app_id":"noauth","uid":"fixture-actor"}`, 400, "configuration missing"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			key := b.store.Prefix + "mcp_oauth_state:" + tc.name
			if err := b.store.Redis.SetEX(t.Context(), key, tc.subject, time.Minute); err != nil {
				t.Fatal(err)
			}
			path := "apps/mcp/callback?code=example&state=" + tc.name
			send(t, b.h, "GET", path, "", "", tc.code, tc.message)
			send(t, b.h, "GET", path, "", "", 400, "Invalid or expired")
		})
	}
}

func TestPrivateAndDisabledAccess(t *testing.T) {
	b := open(t)
	b.seed(t, "plugins_data/foreign", data{"private": false, "uid": "fixture-creator", "approved": true})
	send(t, b.h, "GET", "apps/foreign/keys", actor, "", 403)
	b.seed(t, "account_deletions/fixture-creator", data{"wipe_status": "pending"})
	send(t, b.h, "GET", "apps/foreign/keys", actor, "", 404)
	send(t, b.h, "POST", "apps/foreign/mcp/refresh", actor, "", 403)
	send(t, b.h, "POST", "apps/unknown/approve?uid=uid", "admin", "", 404)
	send(t, b.h, "POST", "apps/tester", "wrong", `{"uid":"viewer","apps":["foreign"]}`, 403)
	b.seed(t, "plugins_data/a", data{"private": true, "uid": actor, "external_integration": data{"app_home_url": "changed"}})
	send(t, b.h, "POST", "apps/a/zapier-connection", "plugin", "", 401)
	send(t, b.h, "GET", "apps/a/backup-audio/other", "plugin", "", 401)
	send(t, b.h, "GET", "personas/twitter/verify-ownership?username=wrong&handle=maker", actor, "", 200, `"verified":false`)
}

func TestMCPDiscoveryFailures(t *testing.T) {
	b := open(t)
	send(t, b.h, "POST", "apps/mcp", actor, `{"name":"A","mcp_server_url":"empty"}`, 422, "No tools found")
	send(t, b.h, "POST", "apps/mcp", actor, `{"name":"A","mcp_server_url":"restricted"}`, 422, "requires authentication")
	send(t, b.h, "POST", "apps/mcp", actor, `{"name":"A","mcp_server_url":"unsupported"}`, 422, "dynamic client registration")
	b.seed(t, "plugins_data/m", data{"uid": actor, "external_integration": data{"mcp_server_url": "restricted"}})
	send(t, b.h, "POST", "apps/m/mcp/refresh", actor, "", 401)
}
