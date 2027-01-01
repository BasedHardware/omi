package edgestore

import (
	"errors"
	"os"
	"testing"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestWorkerFlagPermissions(t *testing.T) {
	bench := docstoretest.Open(t)
	host := os.Getenv(docstoretest.HostEnv)
	reader := bench.FlagReader(t, true, true)
	seed := reader
	seed.Emulator = host
	writer := docstoretest.Raw(t, seed)
	if _, err := writer.Doc("omi_flags_meta/state").Set(t.Context(), map[string]any{"version": 17}); err != nil {
		t.Fatal(err)
	}
	if _, err := writer.Doc("omi_flags/receipt_long_poll").Set(t.Context(), map[string]any{"active": true}); err != nil {
		t.Fatal(err)
	}

	for _, restricted := range []docstore.Config{bench.FlagReader(t, false, true), bench.FlagReader(t, true, false)} {
		if workerFlags(t, restricted).WorkerSnapshot(t.Context()).Loaded {
			t.Fatal("cold snapshot loaded without both get and list")
		}
	}
	checkFlagReads(t, reader)
	_, err := docstoretest.Raw(t, reader).Doc("omi_flags/write_probe").Create(t.Context(), map[string]any{"active": false})
	checkDeniedCreate(t, err)
}

func TestWorkerFlagCloudIAM(t *testing.T) {
	reader, client := docstoretest.DevFlagReader(t)
	checkFlagReads(t, reader)
	_, err := client.Doc("omi_flags/write_probe").Create(t.Context(), map[string]any{"active": false})
	checkDeniedCreate(t, err)
}

func workerFlags(t *testing.T, cfg docstore.Config) *Flags {
	t.Helper()
	store, err := docstore.Open(t.Context(), cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := store.Close(); err != nil {
			t.Error(err)
		}
	})
	return NewFlags(FlagsConfig{Docs: store}, clock.System{}, quiet())
}

func checkFlagReads(t *testing.T, cfg docstore.Config) {
	t.Helper()
	snapshot := workerFlags(t, cfg).WorkerSnapshot(t.Context())
	rule, found := ruleNamed(snapshot, "receipt_long_poll")
	if !snapshot.Loaded || snapshot.Version != 17 || !found || !rule.Active {
		t.Fatal("expected version 17 with the active receipt_long_poll rule")
	}

	cfg.Database = "workerd-iam-other"
	other := workerFlags(t, cfg)
	_, getErr := other.readVersion(t.Context())
	_, listErr := other.readRules(t.Context())
	for _, err := range []error{getErr, listErr} {
		var call *docstore.CallError
		if !errors.As(err, &call) || call.Code != codes.PermissionDenied.String() {
			t.Fatalf("unrelated database read returned %v, want PermissionDenied", err)
		}
	}
}

func checkDeniedCreate(t *testing.T, err error) {
	t.Helper()
	if status.Code(err) != codes.PermissionDenied {
		t.Fatalf("create returned %s, want PermissionDenied", status.Code(err))
	}
}
