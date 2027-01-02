package mcpoauth

import (
	"context"
	"encoding/json"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func sameJSON(t *testing.T, got, want any) bool {
	t.Helper()
	a, err := json.Marshal(got)
	if err != nil {
		t.Fatal(err)
	}
	b, err := json.Marshal(want)
	if err != nil {
		t.Fatal(err)
	}
	return string(a) == string(b)
}

type batchCaller struct{ apix.Call }

func (batchCaller) Tenant() string { return "uid" }

type batchLimiter struct {
	HostedProduct
	slots int
}

func (l *batchLimiter) Take(_ context.Context, _ apix.RateLimit, _ string) (apix.Count, error) {
	l.slots++
	if l.slots == 1 {
		return apix.Count{}, errors.New("limiter unavailable")
	}
	return apix.Count{Current: 2, Max: 1, TTLSeconds: 1}, nil
}

func TestMCPBatchLimiterOutage(t *testing.T) {
	for _, path := range []string{"/v1/mcp", "/v1/mcp/sse"} {
		limit := mcpLimit("POST", path)
		if limit.Name != "mcp:sse" || limit.Outage != apix.OutageAllow {
			t.Fatal(limit)
		}
	}
	p := Ports{hosted: &batchLimiter{}}
	if err := p.admitBatch(t.Context(), batchCaller{}, 2); err != nil {
		t.Fatal(err)
	}
	l := &batchLimiter{}
	p.hosted = l
	if err := p.admitBatch(t.Context(), batchCaller{}, 3); err == nil || l.slots != 2 {
		t.Fatal("missed live limit after transient outage")
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	p.hosted = &batchLimiter{}
	if err := p.admitBatch(ctx, batchCaller{}, 2); err == nil {
		t.Fatal("admitted canceled request")
	}
}

type eventProduct struct {
	HostedProduct
	allowed bool
}

func (p eventProduct) CanListEvents(context.Context, apix.Call) bool { return p.allowed }

func TestEventDiscovery(t *testing.T) {
	for _, tc := range []struct{ routed, allowed bool }{{true, true}, {true, false}, {false, true}} {
		p := Ports{hosted: eventProduct{allowed: tc.allowed}, events: tc.routed}
		visible := tc.routed && tc.allowed
		for _, method := range []string{"initialize", "server/discover", "events/list"} {
			m := object{"jsonrpc": "2.0", "method": method, "id": "one", "params": object{"clientInfo": object{"name": "openai-mcp"}}}
			reply := p.dispatch(t.Context(), batchCaller{}, m, "/v1/mcp", false)
			if method == "events/list" && !visible {
				if !sameJSON(t, reply, failure("one", -32601, "Method not found: events/list")) {
					t.Fatal(reply)
				}
				continue
			}
			d, ok := reply["result"].(object)
			if !ok {
				t.Fatal(reply)
			}
			if method == "events/list" {
				if d["ttlMs"] != 3600000 || d["cacheScope"] != "private" || d["resultType"] != nil {
					t.Fatal(d)
				}
				continue
			}
			want := object{"tools": object{}}
			if visible {
				want["events"] = object{}
				want["extensions"] = object{"io.modelcontextprotocol/events": object{}}
			}
			if !sameJSON(t, d["capabilities"], want) {
				t.Fatal(d)
			}
		}
	}
}

func TestEventListWire(t *testing.T) {
	p := Ports{hosted: eventProduct{allowed: true}, events: true}
	headers := map[string]string{"Mcp-Method": "events/list", "Mcp-Protocol-Version": version}
	in := apix.Input{Body: []byte(`{"jsonrpc":"2.0","id":"one","method":"events/list","params":{"_meta":{"io.modelcontextprotocol/clientCapabilities":{}}}}`), Header: func(k string) string { return headers[k] }}
	run := func() output {
		t.Helper()
		out, err := p.handleRPC(t.Context(), batchCaller{}, in, "/v1/mcp/sse")
		if err != nil {
			t.Fatal(err)
		}
		return out
	}
	bodyObj, ok := run().Body.(object)
	if !ok {
		t.Fatal("expected object body")
	}
	got, ok := bodyObj["result"].(object)
	if !ok {
		t.Fatal(bodyObj)
	}
	if got["resultType"] != "complete" || !sameJSON(t, got["_meta"], object{"io.modelcontextprotocol/serverInfo": serverInfo()}) {
		t.Fatal(got)
	}
	rows, ok := got["events"].([]object)
	if !ok || len(rows) != 1 || rows[0]["name"] != "button.pressed" || !sameJSON(t, rows[0]["delivery"], []string{"webhook"}) {
		t.Fatal(rows)
	}
	payload, ok := rows[0]["payloadSchema"].(object)
	if !ok || payload["additionalProperties"] != false || !sameJSON(t, payload["required"], []string{"message_id", "text", "spoken_at"}) {
		t.Fatal(payload)
	}
	headers["Mcp-Name"] = "button.pressed"
	out := run()
	if out.Status != 400 || !sameJSON(t, out.Body, failure("one", -32020, "Mcp-Name header does not match the params.name for this message.")) {
		t.Fatal(out)
	}
}

func TestEventVersions(t *testing.T) {
	const list = `{"jsonrpc":"2.0","id":"one","method":"events/list"}`
	const declared = `{"jsonrpc":"2.0","id":"one","method":"events/list","_meta":{"io.modelcontextprotocol/protocolVersion":"future"}}`
	for _, tc := range []struct {
		header, body string
		status       int
		want         object
	}{
		{"future", list, 400, unsupportedVersion(nil, "future")},
		{"", declared, 0, unsupportedVersion("one", "future")},
		{"", "[" + declared + "]", 0, unsupportedVersion(nil, "future")},
		{"", `[{"jsonrpc":"2.0","id":"init","method":"initialize"},` + list + "]", 0, failure(nil, -32600, "JSON-RPC batch requests are not supported for protocol version 2025-11-25.")},
		{"2025-03-26", `[{"jsonrpc":"2.0","id":"init","method":"initialize"},` + list + "]", 0, failure(nil, -32020, "Conflicting MCP protocol versions across the request header and batch messages.")},
	} {
		in := apix.Input{Body: []byte(tc.body), Header: func(key string) string {
			if key == "Mcp-Protocol-Version" {
				return tc.header
			}
			return ""
		}}
		got, err := (Ports{}).handleRPC(t.Context(), batchCaller{}, in, "/v1/mcp")
		if err != nil || got.Status != tc.status || !sameJSON(t, got.Body, tc.want) {
			t.Fatalf("%s: %+v %v", tc.body, got, err)
		}
	}
}
