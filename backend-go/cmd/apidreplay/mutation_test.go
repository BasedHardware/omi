package apidreplay

import (
	"bytes"
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
)

// A new optimistic mutation names the exact server revision from seeding.
// Replace the digest only in the expectation. The actual receipt is compared intact.
func bindMutationRevision(t *testing.T, c *parityCase, seeded []byte) {
	t.Helper()
	if !strings.HasSuffix(c.When.Path, "/mutations") || !bytes.Contains(c.When.JSON, []byte("<seed-revision>")) {
		return
	}
	var seed struct {
		Writes []struct {
			Update time.Time `json:"updateTime"`
		} `json:"writeResults"`
	}
	if err := json.Unmarshal(seeded, &seed); err != nil || len(seed.Writes) == 0 {
		t.Fatalf("missing seed revision: %v", err)
	}
	rev := seed.Writes[0].Update.UTC()
	c.When.JSON = bytes.Replace(c.When.JSON, []byte("<seed-revision>"), []byte(rev.Format(time.RFC3339Nano)), 1)
	if len(c.Then.FirestoreAfter) == 0 {
		return
	}
	var in map[string]any
	if err := json.Unmarshal(c.When.JSON, &in); err != nil {
		t.Fatal(err)
	}
	instant := rev.Format("2006-01-02T15:04:05.000000")
	instant = strings.TrimSuffix(instant, ".000000") + "+00:00"
	intent, ok := rules.CanonicalJSON(map[string]any{"base_revision": instant, "operation": in["operation"]}, true)
	if !ok {
		t.Fatal("invalid intent")
	}
	for path, doc := range c.Then.FirestoreAfter {
		if strings.Contains(path, "/mutation_receipts/") {
			digest := asObject(asObject(asObject(doc)["fields"])["fingerprint"])
			if digest["stringValue"] != "<seed-fingerprint>" {
				t.Fatal("missing Python fingerprint check")
			}
			digest["stringValue"] = hashHex(intent)
		}
	}
}
