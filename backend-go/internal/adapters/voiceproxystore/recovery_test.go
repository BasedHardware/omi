package voiceproxystore

import (
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestColdReleaseFailureRetries(t *testing.T) {
	t.Parallel()
	healthy := docstoretest.Open(t)
	failed, err := docstore.Open(t.Context(), docstore.Config{Project: "demo-voiceproxy-recovery", Emulator: os.Getenv(docstoretest.HostEnv)})
	if err != nil {
		t.Fatal(err)
	}
	if closeErr := failed.Close(); closeErr != nil {
		t.Fatal(closeErr)
	}
	r, err := NewReleases(failed, func() {})
	if err != nil {
		t.Fatal(err)
	}
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{})
	if _, readErr := r.Live(t.Context(), call); readErr == nil {
		t.Fatal("expected a cold read error")
	}
	r.docs = healthy.Store
	rows, err := r.Live(t.Context(), call)
	if err != nil || rows == nil {
		t.Fatalf("recovered empty feed: %v, %v", rows, err)
	}
}
