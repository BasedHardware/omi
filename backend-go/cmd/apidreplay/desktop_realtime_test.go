package apidreplay

import (
	"compress/gzip"
	"encoding/json"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatextrasstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usagequotastore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestDesktopRealtimeUsage(t *testing.T) {
	t.Parallel()
	host := desktopStores(t)
	var rows []json.RawMessage
	desktopRecording(t, "usage", &rows)
	if len(rows) != 66 {
		t.Fatalf("usage cases %d", len(rows))
	}
	for _, raw := range rows {
		var c parityCase
		if err := json.Unmarshal(raw, &c); err != nil {
			t.Fatal(err)
		}
		t.Run(c.ID, func(t *testing.T) {
			t.Parallel()
			replayOne(t, host, leaseRedis(t), raw, c.When.Path, c.ID, func(_ *testing.T, e env) apix.Unit {
				return chatextras.RealtimeUsage(chatextras.Ports{Clock: e.Clock, Store: &chatextrasstore.Store{DB: e.Docs, Clock: e.Clock}, Billing: usagequotastore.New(e.Docs, e.Clock)})
			}, nil)
		})
	}
}

func desktopStores(t *testing.T) string {
	t.Helper()
	host := docstoretest.Host()
	if host == "" && os.Getenv("TEST_FIRESTORE_REQUIRED") != "1" {
		t.Skip("run through scripts/with-firestore.sh")
	}
	if host == "" {
		t.Fatal("missing emulator")
	}
	return host
}

func desktopRecording(t *testing.T, name string, rows any) {
	t.Helper()
	file, err := os.Open("../../internal/api/chatextras/testdata/" + name + ".json.gz")
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := file.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	}()
	gz, err := gzip.NewReader(file)
	if err != nil {
		t.Fatal(err)
	}

	if err = json.NewDecoder(gz).Decode(rows); err != nil {
		t.Fatal(err)
	}
	if err = gz.Close(); err != nil {
		t.Fatal(err)
	}
}
