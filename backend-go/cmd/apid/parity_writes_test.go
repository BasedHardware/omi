//go:build apidfixture

package main

import (
	"net"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// TestParityWrites includes sync upload validation. The generator sends no
// audio. A request reaching object storage must fail locally.
func TestParityWrites(t *testing.T) {
	if os.Getenv("COHORT") != "6" {
		t.Skip("extended parity only")
	}
	if os.Getenv("FIRESTORE_EMULATOR_HOST") != "127.0.0.1:18085" || os.Getenv("FIRESTORE_PROJECT") != "demo-parity" {
		t.Fatal("expected parity emulator")
	}
	units, err := os.ReadFile(filepath.Join(os.Getenv("PARITY_DIR"), "units"))
	if err != nil {
		t.Fatal(err)
	}
	client, err := gcs.NewService(t.Context(), option.WithoutAuthentication(), option.WithEndpoint("http://127.0.0.1:1/storage/v1/"))
	if err != nil {
		t.Fatal(err)
	}
	objects := batchobjects.Store{Objects: client.Objects, Bucket: "demo-parity", Namespace: "batch_pipeline_local"}
	b := batch{uploadObjects: batchobjects.SessionObjects{Store: objects, Codec: crypt.New(os.Getenv("ENCRYPTION_SECRET"))}}
	opt := options{addr: "127.0.0.1:18102", ops: "127.0.0.1:18103", mode: ModeFull, names: strings.Split(string(units), ",")}
	if err := b.serve(t.Context(), opt, registeredUnits(), func(net.Addr, net.Addr) error { return nil }); err != nil {
		t.Fatal(err)
	}
}
