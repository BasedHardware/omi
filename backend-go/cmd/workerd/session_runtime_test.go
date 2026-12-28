package main

import (
	"context"
	"log/slog"
	"os"
	"strings"
	"testing"

	"google.golang.org/grpc/codes"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestSessionDeletionStartup(t *testing.T) {
	db := docstoretest.Open(t)
	_, _, pool, q := openSessionHTTPTestStores(t)
	cfg := config{databaseURL: pool.Config().ConnString()}
	host := os.Getenv(docstoretest.HostEnv)
	t.Setenv(docstoretest.HostEnv, "")
	database := docstore.Config{Project: strings.Split(db.Raw.Doc("users/owner").Path, "/")[1], Emulator: host}
	reads := 0
	accounting := docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(collection, kind, caller string, n int) {
			if collection == docstore.MarkerCollection && kind == "not_found" && caller == "workerd:batch_get" {
				reads += n
			}
		},
	}
	startup, cancel := context.WithTimeout(t.Context(), startupTimeout)
	defer cancel()
	_, _, _, closeStores, err := openSessionStores(t.Context(), startup, cfg, database, q, accounting, slog.Default())
	if err != nil {
		t.Fatal(err)
	}
	closeStores()
	if reads != 1 {
		t.Errorf("startup read %d missing markers, want one", reads)
	}

	// A refused read must stop startup before the first claim.
	marker := docstore.MarkerCollection + "/" + preflightMarkerProbeID
	database.Emulator = docstoretest.RefusingEndpoint(t, host, codes.PermissionDenied, marker)
	_, _, _, closeStores, err = openSessionStores(t.Context(), startup, cfg, database, q, accounting, slog.Default())
	if err == nil {
		closeStores()
		t.Fatal("session stores opened without a readable deletion marker")
	}
}
