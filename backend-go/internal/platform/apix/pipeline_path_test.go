package apix_test

import (
	"net/http"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestEncodedSlashRoutesBeforeAdmission(t *testing.T) {
	const prefix = "/v1/proactivity/items/"
	const suffix = "/outcomes"
	for _, tc := range []struct {
		name, id, uid, wantBody string
		status, reads           int
	}{
		{"encoded slash with credentials", "item%2Fone", testUID, `{"detail":"Not Found"}`, 404, 0},
		{"encoded slash without credentials", "item%2fone", "", `{"detail":"Not Found"}`, 404, 0},
		{"normal ID", "item-one", testUID, `{"tenant":"uid-test-1","class":"admin_key_uid","body":"","id":"item-one"}`, 200, 1},
		{"literal percent escape", "item%252Fone", testUID, `{"tenant":"uid-test-1","class":"admin_key_uid","body":"","id":"item%2Fone"}`, 200, 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			b := newBench(t, unitOf(route(http.MethodPost, prefix+"{id}"+suffix, userPolicy(), echo)))
			if tc.status == 404 && tc.uid != "" {
				b.gate.set(tc.uid, apix.Marker{Exists: true, Status: "deleting"})
			}
			w := b.do(t, request{method: http.MethodPost, path: prefix + tc.id + suffix, uid: tc.uid})
			if w.Code != tc.status || w.Body.String() != tc.wantBody || b.gate.reads != tc.reads {
				t.Fatalf("got %d %s with %d gate reads, want %d %s with %d reads", w.Code, w.Body, b.gate.reads, tc.status, tc.wantBody, tc.reads)
			}
		})
	}
}
