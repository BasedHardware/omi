// Package docstoretest gives a test its own Firestore project on the emulator.
package docstoretest

import (
	"cmp"
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"os"
	"testing"

	"cloud.google.com/go/firestore"
	"google.golang.org/api/option"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/lostreply"
)

const (
	// HostEnv names the variable holding the emulator's host:port. scripts/with-firestore.sh
	// sets it.
	HostEnv = "FIRESTORE_EMULATOR_HOST"
	// RequiredEnv names the variable that, when set to 1, turns a missing emulator from a
	// skip into a failure.
	RequiredEnv = "TEST_FIRESTORE_REQUIRED"

	// takenEnv holds the emulator's address after TakeHost.
	takenEnv = "TEST_FIRESTORE_TAKEN_HOST"
)

// TakeHost removes HostEnv from this process's environment, where Host still finds the address.
// The Firestore client dials HostEnv itself and then drops a store's accounting and proxies, so
// without this every test that needs either must clear the variable with Setenv, which a parallel
// test may not do. Call it from TestMain; the package's tests then read Host, not HostEnv.
func TakeHost() error {
	host := os.Getenv(HostEnv)
	if host == "" {
		return nil
	}
	return errors.Join(os.Setenv(takenEnv, host), os.Unsetenv(HostEnv))
}

// Host returns the emulator's address, or an empty string when there is no emulator.
func Host() string { return cmp.Or(os.Getenv(HostEnv), os.Getenv(takenEnv)) }

// hideHost makes the Firestore client use the endpoint it is given.
func hideHost(tb testing.TB) {
	tb.Helper()
	if os.Getenv(HostEnv) != "" {
		tb.Setenv(HostEnv, "")
	}
}

// Bench is one test's Firestore: a fenced store, and a raw client to arrange and inspect
// documents without the fence.
type Bench struct {
	Store *docstore.Store
	Raw   *firestore.Client

	config docstore.Config
}

// Open returns a bench on a project id no other test uses. Without the emulator the test
// is skipped, or fails when RequiredEnv is 1.
func Open(tb testing.TB) Bench {
	tb.Helper()
	return open(tb, "")
}

// OpenLossy is Open with a store that loses the reply of the first request containing match,
// after the emulator carried it out. The raw client loses nothing. match is best the name of a
// field that only the write under test sends.
func OpenLossy(tb testing.TB, match string) (bench Bench, lost func() int) {
	tb.Helper()
	Open(tb) // Skips or fails without an emulator.
	addr, lost := lostreply.Proxy(tb, Host(), match)
	return open(tb, addr), lost
}

// OpenAccounted is Open with accounting on the fenced store, so a test can
// count the reads and writes one operation bills. The raw client is not counted.
func OpenAccounted(tb testing.TB, accounting docstore.Accounting) Bench {
	tb.Helper()
	return open(tb, "", accounting)
}

func open(tb testing.TB, proxied string, accounting ...docstore.Accounting) Bench {
	tb.Helper()
	host := Host()
	if host == "" {
		if os.Getenv(RequiredEnv) == "1" {
			tb.Fatalf("%s is not set and %s=1: this run must not skip Firestore tests", HostEnv, RequiredEnv)
		}
		tb.Skipf("no Firestore emulator: run through scripts/with-firestore.sh (make check)")
	}
	suffix := make([]byte, 6)
	if _, err := rand.Read(suffix); err != nil {
		tb.Fatal(err)
	}
	project := "demo-" + hex.EncodeToString(suffix)
	ctx := context.Background()
	if len(accounting) > 0 || proxied != "" {
		// The client dials the emulator variable itself and drops the accounting
		// interceptors and the proxy; an explicit endpoint keeps them.
		hideHost(tb)
	}
	config := docstore.Config{Project: project, Emulator: host}
	storeConfig := config
	storeConfig.Emulator = cmp.Or(proxied, host)
	store, err := docstore.Open(ctx, storeConfig, accounting...)
	if err != nil {
		tb.Fatal(err)
	}
	raw := Raw(tb, config)
	tb.Cleanup(func() {
		if err := store.Close(); err != nil {
			tb.Error(err)
		}
	})
	return Bench{Store: store, Raw: raw, config: config}
}

// ownerCredentials is the token the Firestore client sends when it dials HostEnv itself. Without
// it the emulator refuses batch writes.
type ownerCredentials struct{}

func (ownerCredentials) GetRequestMetadata(context.Context, ...string) (map[string]string, error) {
	return map[string]string{"authorization": "Bearer owner"}, nil
}

func (ownerCredentials) RequireTransportSecurity() bool { return false }

// Raw opens an unfenced client for the emulator database that cfg names.
func Raw(tb testing.TB, cfg docstore.Config) *firestore.Client {
	tb.Helper()
	client, err := firestore.NewClientWithDatabase(context.Background(), cfg.Project, cmp.Or(cfg.Database, firestore.DefaultDatabaseID),
		option.WithEndpoint(cfg.Emulator), option.WithoutAuthentication(),
		option.WithGRPCDialOption(grpc.WithTransportCredentials(insecure.NewCredentials())),
		option.WithGRPCDialOption(grpc.WithPerRPCCredentials(ownerCredentials{})))
	if err != nil {
		tb.Fatal(err)
	}
	tb.Cleanup(func() {
		if err := client.Close(); err != nil {
			tb.Error(err)
		}
	})
	return client
}

// Mark writes owner's deletion marker with the given fields.
func (b Bench) Mark(tb testing.TB, owner string, fields map[string]any) {
	tb.Helper()
	_, err := b.Raw.Collection(docstore.MarkerCollection).Doc(owner).Set(context.Background(), fields)
	if err != nil {
		tb.Fatal(err)
	}
}

// SetAll writes many documents, keyed by path, without the fence. A BulkWriter's End reports no
// refused write, so each result is checked.
func (b Bench) SetAll(tb testing.TB, documents map[string]map[string]any) {
	tb.Helper()
	writer := b.Raw.BulkWriter(context.Background())
	jobs := make([]*firestore.BulkWriterJob, 0, len(documents))
	for path, fields := range documents {
		job, err := writer.Set(b.Raw.Doc(path), fields)
		if err != nil {
			tb.Fatal(err)
		}
		jobs = append(jobs, job)
	}
	writer.End()
	for _, job := range jobs {
		if _, err := job.Results(); err != nil {
			tb.Fatal(err)
		}
	}
}

// Exists reports whether the document at path exists.
func (b Bench) Exists(tb testing.TB, path string) bool {
	tb.Helper()
	_, err := b.Raw.Doc(path).Get(context.Background())
	if status.Code(err) == codes.NotFound {
		return false
	}
	if err != nil {
		tb.Fatal(err)
	}
	return true
}
