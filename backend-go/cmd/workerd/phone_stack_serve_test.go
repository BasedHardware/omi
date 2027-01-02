package main

import (
	"encoding/pem"
	"net/http"
	"net/http/httptest"
	"os"
	"os/signal"
	"path/filepath"
	"syscall"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// TestServePhoneStack serves the real session routes on a real Postgres to
// backend/testing/phone_upload_stack, which sends it the phone's uploads. It
// admits, answers status and seals. No worker transcribes.
func TestServePhoneStack(t *testing.T) {
	t.Parallel()
	dir := os.Getenv("OMI_PHONE_STACK_GO_DIR")
	if dir == "" {
		t.Skip("started by backend/testing/phone_upload_stack")
	}
	store, privacy, _, q := openSessionHTTPTestStores(t)
	edge := sessionHTTP{
		queue: q, store: store, intake: session.Intake{Queue: q, Store: store, Objects: &memoryObjects{}}, admitUpload: privacy.AdmitPrepared,
		secret: []byte(os.Getenv("GO_BATCH_SESSION_EDGE_KEY")), clock: clock.System{}, byok: true, nativeRecord: true,
	}
	mux := http.NewServeMux()
	edge.mount(mux)
	server := httptest.NewTLSServer(mux)
	defer server.Close()
	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGTERM)
	certificate := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: server.Certificate().Raw})
	for name, content := range map[string][]byte{"cert.pem": certificate, "url": []byte(server.URL)} {
		// The runner waits for the file, so it must appear complete.
		path := filepath.Join(dir, name)
		if err := os.WriteFile(path+".tmp", content, 0o600); err != nil {
			t.Fatal(err)
		}
		if err := os.Rename(path+".tmp", path); err != nil {
			t.Fatal(err)
		}
	}
	<-stop
}
