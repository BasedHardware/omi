package appswrite

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"

	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type probes struct {
	Offline
	payments int
}

func (p *probes) PaymentLink(_ context.Context, _ apix.Call, _ string, _, _ data) error {
	p.payments++
	return nil
}

func (*probes) Manifest(_ context.Context, _ apix.Call, _ string, _ bool) (map[string]any, error) {
	return data{"tools": []any{data{"name": "echo", "endpoint": "/echo", "description": "echo"}}, "chat_messages": data{"enabled": true}}, nil
}

func TestD5(t *testing.T) {
	p := &probes{}
	b := withPorts(t, Ports{Billing: p, Integrations: p})
	result := b.send(t, alice, "POST", "apps", `app_data={"name":"Paid","category":"tools","description":"Test","capabilities":["chat"],"is_paid":true,"price":2,"payment_plan":"monthly_recurring"}`, 200)
	if p.payments != 1 {
		t.Fatal(p.payments)
	}
	b.id = str(result, "app_id")
	b.send(t, alice, "PATCH", "apps/@", `app_data={"price":2,"is_paid":true,"payment_plan":"monthly_recurring"}`, 200)
	if p.payments != 1 {
		t.Fatal("unchanged price")
	}
	b.send(t, alice, "POST", "apps/@/refresh-manifest", "", 400)
	b.send(t, alice, "PATCH", "apps/@", `app_data={"external_integration":{"app_home_url":"https://example.invalid","chat_tools_manifest_url":"https://example.invalid/tools"}}`, 200)
	b.send(t, bob, "POST", "apps/@/refresh-manifest", "", 403)
	out := b.send(t, alice, "POST", "apps/@/refresh-manifest", "", 200)
	d := b.read(t, "")
	if out["tools_count"] != 1.0 || obj(list(d["chat_tools"])[0])["endpoint"] != "https://example.invalid/echo" || obj(d["external_integration"])["chat_messages_enabled"] != true {
		t.Fatal("incorrect manifest")
	}
}

func TestProjection(t *testing.T) {
	b := open(t)
	b.seed(t, data{"access_token": "redact-me", "external_integration": data{"auth_steps": []any{data{"client_secret": "redact-me"}}}})
	b.send(t, alice, "POST", enable, "", 200)
	key := "apps:projection:v2:" + b.id
	raw := b.cmd(t, "GET", key)
	if raw == "" || strings.Contains(raw, "redact-me") {
		t.Fatal("bad redaction")
	}
	if _, ttl, e := b.redis("TTL", key); e != nil || ttl < 590 || ttl > 600 {
		t.Fatal(ttl, e)
	}
	if b.read(t, "")["access_token"] != "redact-me" {
		t.Fatal("changed original")
	}
	b.seed(t, data{"uid": bob})
	b.send(t, owner, "DELETE", "apps/@", "", 403)
	b.send(t, bob, "DELETE", "apps/@", "", 200)
	b.number(t, 0, "EXISTS", key)
}

func TestConcurrentReviews(t *testing.T) {
	b := open(t)
	b.seed(t, nil)
	t.Run("writers", func(t *testing.T) {
		for i := range 8 {
			uid := fmt.Sprintf("reviewer-771-%d", i)
			t.Run(uid, func(t *testing.T) {
				t.Parallel()
				b.send(t, uid, "POST", submit, `{"score":4}`, 200)
			})
		}
	})
	var all map[string]data
	if err := json.Unmarshal([]byte(b.cmd(t, "GET", "plugins:"+b.id+":reviews")), &all); err != nil {
		t.Fatal(err)
	}
	if len(all) != 8 {
		t.Fatal(len(all))
	}
	for uid := range all {
		if b.read(t, "/reviews/"+uid)["score"] != 4.0 {
			t.Fatal("missing score")
		}
	}
}
