//go:build apidfixture

package main

import (
	"encoding/pem"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/jackc/pgx/v5/pgxpool"
)

// TestParityStatus serves only the workerd status RPC until run.sh stops it.
func TestParityStatus(t *testing.T) {
	dir, url := os.Getenv("PARITY_DIR"), os.Getenv("TEST_DATABASE_URL")
	if dir == "" {
		t.Skip("started by parity/run.sh")
	}
	if !strings.HasPrefix(url, "postgres://postgres@127.0.0.1:") {
		t.Fatal("need disposable postgres")
	}
	var cfg config
	if err := cfg.readPolicy(os.LookupEnv); err != nil {
		t.Fatal(err)
	}
	q, err := queue.Open(t.Context(), url, cfg.policy, nil, nil, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	defer q.Close()
	pool, err := pgxpool.New(t.Context(), url)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	edge := sessionHTTP{store: sessionstore.New(pool, q), queue: q, clock: clock.System{}, secret: []byte(os.Getenv("GO_BATCH_SESSION_EDGE_KEY"))}
	mux := http.NewServeMux()
	mux.Handle("GET "+sessionStatusPath+"{handle}", edge.auth(edge.status))
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer parity-local-workerd" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		mux.ServeHTTP(w, r)
	}))
	defer server.Close()
	cert := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: server.Certificate().Raw})
	if err := os.WriteFile(filepath.Join(dir, "worker.pem"), cert, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "worker.url"), []byte(server.URL), 0600); err != nil {
		t.Fatal(err)
	}
	<-t.Context().Done()
}
