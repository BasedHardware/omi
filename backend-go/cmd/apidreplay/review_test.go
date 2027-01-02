package apidreplay

import (
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/cmd/apid/reviewwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

// Match batch.review, including its inactive directory and cell pools.
func TestReviewReads(t *testing.T) {
	t.Parallel()
	t.Helper()
	records := pythonRecords(t)
	replay(t, unpackCases(t, "review"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		on := strings.EqualFold(strings.TrimSpace(e.Variables["REVIEW_SURFACE_MODE"]), "on")
		spaces := strings.EqualFold(e.Variables["SPACES_SYNC_API_ENABLED"], "true")
		u := review.Unit(reviewstore.New(e.Docs, e.Clock, pageSecret, nil), on, func() bool { return review.OpenLoopsEnabled(e.Variables["OPEN_LOOPS_ENABLED"]) })
		changes := review.ChangesUnit(reviewwire.Changes(e.Docs, e.Clock, pageSecret), reviewstore.NewSpaces(nil, nil, e.Clock), on, spaces)
		u.Routes = append(u.Routes, changes.Routes...)
		u.Reasons = review.Reasons()
		return u
	}, func(deps *apitest.Deps) {
		deps.RecordsActivity = records
		deps.Auth = make(apix.Authenticators)
		deps.Auth[apix.AuthFirebaseUser] = memoryIdentity{}
	})
}
