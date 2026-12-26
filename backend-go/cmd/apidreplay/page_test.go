package apidreplay

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func revealOffers(t *testing.T, uid string, before, after map[string]any) {
	t.Helper()
	codec := crypt.New("apidreplay-secret-0123456789abcdef0123")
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

// Python encrypted these fixtures for caseUID. Each replay uses a fresh owner.
func rekeyPage(t *testing.T, uid string, docs map[string]json.RawMessage) {
	t.Helper()
	src := crypt.New("test-encryption-secret-for-e2e-testing-32chars!")
	dst := crypt.New("apidreplay-secret-0123456789abcdef0123")
	for path, raw := range docs {
		if !strings.Contains(string(raw), "review_encrypted_v1") {
			continue
		}
		var doc map[string]any
		if err := json.Unmarshal(raw, &doc); err != nil {
			t.Fatal(err)
		}
		for _, field := range asObject(doc["fields"]) {
			fields := asObject(asObject(asObject(field)["mapValue"])["fields"])
			envelope := asObject(fields["review_encrypted_v1"])
			if len(envelope) == 0 {
				continue
			}
			cipher, ok := envelope["stringValue"].(string)
			if !ok {
				t.Fatal("invalid encrypted field")
			}
			payload, err := src.Open(caseUID, cipher)
			if err != nil {
				t.Fatal(err)
			}
			envelope["stringValue"], err = dst.Seal(uid, payload)
			if err != nil {
				t.Fatal(err)
			}
		}
		docs[path] = json.RawMessage(compact(t, doc))
	}
}
