package userstailstore

import (
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
)

// Every user route must stop at the account gate before decode or external effects.
func TestAllAdmissions(t *testing.T) {
	h := setup(t, false)
	h.b.Mark(t, owner, doc{"wipe_status": "pending"})
	for _, r := range userstail.Unit(userstail.Ports{}).Routes {
		path := strings.NewReplacer("{person_id}", "p", "{sample_index}", "0").Replace(r.Pattern)
		request := r.Method + " " + path
		if strings.Contains(path, "deletion-batch-purges") {
			continue
		}
		h.check(t, request, "", 401, "", "Authorization", "")
		h.check(t, request, "", 403, "")
	}
	if len(h.f.events) != 0 {
		t.Fatal(h.f.events)
	}
}
