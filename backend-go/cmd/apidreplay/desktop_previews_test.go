package apidreplay

import (
	"bytes"
	"compress/gzip"
	"encoding/json"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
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
	t.Parallel()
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
	t.Parallel()
	replayDesktopValidation(t, "validation", 108, publisherMount(nil))
}

func replayDesktopValidation(t *testing.T, fixture string, count int, mount build) {
	t.Helper()
	host := desktopStores(t)
	var cases []json.RawMessage
	readPublisherCases(t, fixture, &cases)
	if len(cases) != count {
		t.Fatalf("validation cases %d", len(cases))
	}
	for _, raw := range cases {
		var c parityCase
		if err := json.Unmarshal(raw, &c); err != nil {
			t.Fatal(err)
		}
		t.Run(c.ID, func(t *testing.T) {
			t.Parallel()
			replayOne(t, host, leaseRedis(t), raw, c.When.Path, c.ID, mount, nil)
		})
	}
}
