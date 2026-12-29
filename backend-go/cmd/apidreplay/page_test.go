package apidreplay

import (
	"bytes"
	"compress/gzip"
	"encoding/json"
	"io"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func revealOffers(t *testing.T, uid string, before, after map[string]any) {
	t.Helper()
	codec := crypt.New(pageSecret)
	for path, doc := range after {
		if !strings.Contains(path, "/review_answers/") || same(t, before[path], doc) {
			continue
		}
		fields := asObject(asObject(doc)["fields"])
		for _, name := range []string{"item", "source"} {
			wrapper := asObject(fields[name])
			for _, key := range []string{"mapValue", "fields", "review_encrypted_v1"} {
				wrapper = asObject(wrapper[key])
			}
			value, ok := wrapper["stringValue"].(string)
			raw, err := codec.Open(uid, value)
			if !ok || err != nil || !json.Valid(raw) {
				t.Fatalf("invalid %s envelope", name)
			}
			delete(wrapper, "stringValue")
			wrapper["decoded"] = json.RawMessage(raw)
		}
	}
}

const pageSecret = "test-encryption-secret-for-e2e-testing-32chars!"

func pageSeed(t *testing.T, raw []byte, c *parityCase) {
	t.Helper()
	var data struct {
		Given struct {
			Packed *struct {
				Data  []byte `json:"data"`
				Count int    `json:"count"`
			} `json:"firestore_packed"`
		} `json:"given"`
	}
	if err := json.Unmarshal(raw, &data); err != nil {
		t.Fatal(err)
	}
	packed := data.Given.Packed
	if packed == nil {
		return
	}
	rd, err := gzip.NewReader(bytes.NewReader(packed.Data))
	if err != nil {
		t.Fatal(err)
	}
	b, err := io.ReadAll(rd)
	if err != nil {
		t.Fatal(err)
	}
	if err := rd.Close(); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(b, &c.Given.Firestore); err != nil || len(c.Given.Firestore) != packed.Count {
		t.Fatalf("packed seed mismatch: %v", err)
	}
}
