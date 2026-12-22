package sessionstore

import (
	"encoding/json"
	"flag"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os/exec"
	"testing"
)

var pythonOracle = flag.String("cr2-python", "", "Python interpreter for the emulator-only equivalent-fence replay")

// TestPythonEquivalent uses the same SQL fixture and seal operation as Handback.
// Python's original comparator needs the empty pass after the last projection.
func TestPythonEquivalent(t *testing.T) {
	if *pythonOracle == "" {
		t.Skip("opt in with -cr2-python")
	}
	for _, size := range []int{0, 101} {
		f := newExternalFixture(t)
		f.start(t)
		f.receipts(t, size)
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			ctx := r.Context()
			uid := string(externalUID)
			store := New(f.Sessions.pool, f.Sessions.queue)
			drained, err := store.SealEpoch(ctx, uid, 1)
			if err != nil || !drained {
				http.Error(w, "not drained", http.StatusConflict)
				return
			}
			receipts, err := store.SealedReceipts(ctx, uid, 1, r.URL.Query().Get("after"))
			if err != nil {
				http.Error(w, "unavailable", http.StatusServiceUnavailable)
				return
			}
			if err := json.NewEncoder(w).Encode(receipts); err != nil {
				t.Error(err)
			}
		}))
		t.Cleanup(server.Close)
		cmd := exec.CommandContext(t.Context(), *pythonOracle, "../../../scripts/parity/cr2_equivalent.py", server.URL, fmt.Sprint(size))
		out, err := cmd.CombinedOutput()
		t.Logf("%s", out)
		if err != nil {
			t.Fatal(err)
		}
	}
}
