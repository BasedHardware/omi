package main

import (
	"bytes"
	"os"
	"path/filepath"
	"testing"
)

func TestReviewMiscOutsideProduction(t *testing.T) {
	for _, pattern := range []string{"routes/*.txt", "values*.yaml", "templates/*.yaml", "*.json"} {
		files, err := filepath.Glob(filepath.Join("../../deploy/apid", pattern))
		if err != nil || len(files) == 0 {
			t.Fatalf("check %s: %v", pattern, err)
		}
		for _, file := range files {
			data, err := os.ReadFile(file)
			if err != nil {
				t.Fatal(err)
			}
			for _, name := range []string{"entity-pages", "GET /v1/entities/{entity_id}/page", "agent-inbox", "GET /v1/mcp/voice-inbox", "POST /v1/mcp/voice-inbox", "messaging-proofs", "POST /v1/messaging/link-proofs", "messaging-settings", "dream-cohort", "voice-proxy", "voice-inbox", "PATCH /v1/messaging/links/{link_id}", "GET /v1/conversations/{conversation_id}/entities"} {
				if bytes.Contains(data, []byte(name)) {
					t.Errorf("%s contains %s", file, name)
				}
			}
		}
	}
}

func TestInboxSecret(t *testing.T) {
	cfg := options{names: []string{"agent-inbox"}, mode: ModeFull}
	b := &batch{}
	t.Setenv("ENCRYPTION_SECRET", "")
	if b.configure(cfg) == nil {
		t.Fatal("inbox requires the owner codec")
	}
	const secret = "demo-inbox-secret-0123456789abcdef"
	t.Setenv("ENCRYPTION_SECRET", secret)
	if err := b.configure(cfg); err != nil || b.secret != secret {
		t.Fatalf("inbox codec: %v", err)
	}
}
