package apidreplay

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// Home display ciphertext is randomized. Compare the complete authenticated
// object to Python's decrypted value before normalizing the display revision.
func revealHome(t *testing.T, uid string, docs map[string]any) {
	t.Helper()
	codec := crypt.New("test-encryption-secret-for-e2e-testing-32chars!")
	for path, doc := range docs {
		if !strings.Contains(path, "/conversations/") {
			continue
		}
		fields := asObject(asObject(doc)["fields"])
		value := asObject(fields["home_display"])
		if len(value) == 0 {
			continue
		}
		blob, ok := value["stringValue"].(string)
		if !ok {
			t.Fatal("missing encrypted card")
		}
		plain, err := codec.Open(uid, blob)
		if err != nil {
			t.Fatal(err)
		}
		var display map[string]any
		if err = json.Unmarshal(plain, &display); err != nil {
			t.Fatal(err)
		}
		value["stringValue"] = compact(t, display)
	}
}
