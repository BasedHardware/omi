package main

import (
	"context"
	"crypto/sha256"
	"fmt"
	"net"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestReviewInboxServer(t *testing.T) {
	bench := docstoretest.Open(t)
	cfg := redistest.Config(t, os.Getenv)
	host, port, err := net.SplitHostPort(cfg.Addr)
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("REDIS_DB_HOST", host)
	t.Setenv("REDIS_DB_PORT", port)
	t.Setenv("REDIS_DB_PASSWORD", cfg.Password)
	t.Setenv("FIRESTORE_PROJECT", strings.Split(bench.Raw.Doc("test/doc").Path, "/")[1])
	t.Setenv("OMI_ENV_STAGE", "local")
	t.Setenv("ENCRYPTION_SECRET", "demo-inbox-secret-0123456789abcdef")
	b := &batch{}
	t.Cleanup(func() {
		if e := b.close(); e != nil {
			t.Error(e)
		}
	})
	ctx := t.Context()
	server, err := b.server(ctx, options{mode: ModeFull, names: []string{"agent-inbox", "mcp-hosted", "voice-inbox"}}, registeredUnits())
	if err != nil {
		t.Fatal(err)
	}
	if b.voiceRedis == nil || b.redis == b.voiceRedis {
		t.Fatal("missing dedicated wait pool")
	}
	uid := redistest.Unique(t, "inbox-")
	const path = "/v1/mcp/voice-inbox"
	run := func(method, url, key string, want int) {
		t.Helper()
		r := httptest.NewRequestWithContext(ctx, method, url, nil)
		if key != "" {
			r.Header.Set("Authorization", "Bearer "+key)
		}
		w := httptest.NewRecorder()
		server.Handler().ServeHTTP(w, r)
		if w.Code != want {
			t.Fatalf("%s %s got %d want %d: %s", method, url, w.Code, want, w.Body.String())
		}
	}
	run("GET", path+"/guide", "", 200)
	run("GET", path, "", 401)
	for _, scope := range []string{"goals.read", "chat.read"} {
		id := uid + "-" + scope
		raw := fmt.Sprintf("%x", sha256.Sum256([]byte(id)))[:32]
		key := "omi_mcp_" + raw
		hash := fmt.Sprintf("%x", sha256.Sum256([]byte(raw)))
		doc := bench.Raw.Doc("mcp_api_keys/" + id)
		initial := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
		fields := map[string]any{"id": id, "name": "Codex (Omi app)", "user_id": uid, "hashed_key": hash, "app_id": "app", "explicit_scopes": true, "scopes": []string{scope}, "last_used_at": initial}
		if _, err = doc.Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
		counter := "rl:mcp:read:mcp:" + uid + ":app:" + id
		t.Cleanup(func() {
			if _, e := b.redis.Del(context.WithoutCancel(ctx), counter, "mcp_api_key:"+hash, "mcp_api_key_auth:"+hash, "users:"+uid+":active:mcp"); e != nil {
				t.Error(e)
			}
		})
		if scope != "chat.read" {
			run("GET", path, key, 403)
			if _, found, e := b.redis.Get(ctx, counter); e != nil || found {
				t.Fatalf("scope refusal charged: %v", e)
			}
		} else {
			run("GET", path, key, 200)
			run("GET", path+"/config", key, 200)
			run("GET", path+"/wait?after=no", key, 422)
			run("POST", path+"/absent/ack", key, 404)
			if val, _, e := b.redis.Get(ctx, counter); e != nil || val != "4" {
				t.Fatalf("shared bucket = %s, %v", val, e)
			}
			if err = b.redis.SetEX(ctx, counter, "300", time.Hour); err != nil {
				t.Fatal(err)
			}
			run("GET", path, key, 429)
			run("HEAD", "/v1/mcp", key, 200)
		}
		snap, e := doc.Get(ctx)
		if e != nil || snap.Data()["last_used_at"] == initial {
			t.Fatalf("missing key use: %v", e)
		}
	}
}
