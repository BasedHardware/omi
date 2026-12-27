package apidreplay

import (
	"bytes"
	"compress/gzip"
	"encoding/json"
	"os"
	"strconv"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func publisherMount(source updates.CandidateSource) build {
	return func(t *testing.T, e env) apix.Unit {
		t.Helper()
		cache, err := updatesstore.NewPointerCache(e.Redis, e.Clock, e.Variables["namespace"], nil)
		if err != nil {
			t.Fatal(err)
		}
		return updates.DesktopPublishers(updatesstore.NewDocuments(e.Docs), cache, source, e.Clock, "apitest-preview-publish-key-0123456789abcdef", "apitest-beta-promotion-token-0123456789abcdef")
	}
}

func TestDesktopPublishersPython(t *testing.T) {
	replay(t, unpackCases(t, "desktop-control"), publisherMount(nil))
}

func readPublisherCases(t *testing.T, name string, out any) {
	t.Helper()
	data, err := os.ReadFile("../../internal/api/updates/rules/testdata/" + name + ".json")
	if err != nil {
		t.Fatal(err)
	}
	var packed struct {
		Data []byte `json:"data"`
	}
	if err = json.Unmarshal(data, &packed); err != nil {
		t.Fatal(err)
	}
	reader, err := gzip.NewReader(bytes.NewReader(packed.Data))
	if err != nil {
		t.Fatal(err)
	}
	decoder := json.NewDecoder(reader)
	decoder.UseNumber()
	if err = decoder.Decode(out); err != nil {
		t.Fatal(err)
	}
	if err = reader.Close(); err != nil {
		t.Fatal(err)
	}
}

func TestDesktopPublisherValidation(t *testing.T) {
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if host == "" && os.Getenv("TEST_FIRESTORE_REQUIRED") != "1" {
		t.Skip("run through scripts/with-firestore.sh")
	}
	if host == "" {
		t.Fatal("missing Firestore emulator")
	}
	redis := redistest.Open(t, os.Getenv)
	var cases []json.RawMessage
	readPublisherCases(t, "validation", &cases)
	if len(cases) != 108 {
		t.Fatalf("validation cases %d", len(cases))
	}
	for i, raw := range cases {
		t.Run(strconv.Itoa(i), func(t *testing.T) { replayOne(t, host, redis, raw, "", publisherMount(nil), nil) })
	}
}
