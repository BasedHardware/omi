package main

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestIntegrationWritesRequireEmulator(t *testing.T) {
	t.Setenv("FIRESTORE_EMULATOR_HOST", "")
	b := batch{docs: new(docstore.Store), mode: ModeRoutes}
	if _, err := b.integrationWrites(); err == nil {
		t.Fatal("expected emulator requirement")
	}
}
