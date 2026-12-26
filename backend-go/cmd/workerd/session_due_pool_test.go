package main

import (
	"context"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
)

func TestDuePoolIsSeparateAndBounded(t *testing.T) {
	f := newHandoverFixture(t)
	credentials := filepath.Join(t.TempDir(), "credentials.json")
	if err := os.WriteFile(credentials, []byte(`{"type":"authorized_user","client_id":"test","client_secret":"test","refresh_token":"test"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("GOOGLE_APPLICATION_CREDENTIALS", credentials)
	cfg := config{databaseURL: f.pool.Config().ConnString(), firestoreProject: strings.Split(f.db.Raw.Doc("users/owner").Path, "/")[1]}
	store, _, _, closeStores, err := openSessionStores(t.Context(), t.Context(), cfg, f.gpu.queue,
		newSessionFirestoreAccounting(prometheus.NewRegistry()), slog.Default())
	if err != nil {
		t.Fatal(err)
	}
	defer closeStores()
	if store.DueReads == nil || store.DueReads.Config().MaxConns != 1 {
		t.Fatal("usage scan needs one dedicated connection")
	}
	conn, err := store.DueReads.Acquire(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Release()
	ctx, cancel := context.WithTimeout(t.Context(), 3*time.Second)
	defer cancel()
	if err = store.Ready(ctx); err != nil {
		t.Fatal(err)
	}
}
