package main

import (
	"strings"
	"testing"
)

func TestRedisTLSFollowsPythonEnv(t *testing.T) {
	t.Setenv("REDIS_DB_HOST", "127.0.0.1")
	t.Setenv("REDIS_DB_PORT", "6379")
	selected := registry{{needsRedis: true}}
	plain := &batch{}
	if err := plain.openSelected(t.Context(), options{}, selected, nil); err != nil || plain.redis == nil {
		t.Fatalf("plain redis: %v", err)
	}
	if err := plain.redis.Close(); err != nil {
		t.Fatal(err)
	}
	// TLS on reaches redisx.New, which refuses a CA file it cannot read.
	t.Setenv("REDIS_DB_TLS", "true")
	t.Setenv("REDIS_DB_TLS_CA_CERT", t.TempDir()+"/missing.pem")
	if err := new(batch).openSelected(t.Context(), options{}, selected, nil); err == nil || !strings.Contains(err.Error(), "TLS CA") {
		t.Fatalf("TLS with a missing CA file: %v", err)
	}
	t.Setenv("REDIS_DB_TLS", "treu")
	if err := new(batch).openSelected(t.Context(), options{}, selected, nil); err == nil || !strings.Contains(err.Error(), "REDIS_DB_TLS") {
		t.Fatalf("unknown REDIS_DB_TLS: %v", err)
	}
}
