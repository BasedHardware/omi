package apidreplay

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/memorystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestMemoryListPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "memory-list"), func(_ *testing.T, e env) apix.Unit {
		return memories.ListUnit(memoryProduct(e))
	}, func(d *apitest.Deps) {
		// The default kit accepts admin credentials on the Firebase path.
		// Keep the two mechanisms separate for owner-specific requests.
		d.Auth = make(apix.Authenticators)
		d.Auth[apix.AuthFirebaseUser] = memoryIdentity{}
	})
}

type memoryIdentity struct{}

func (memoryIdentity) Authenticate(_ context.Context, _ apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	switch in.Header("Authorization") {
	case "":
		return apix.Principal{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Authorization header not found"}
	case "Bearer synthetic-owner":
		return apix.Principal{Class: apix.AuthFirebaseUser, Tenant: caseUID}, nil
	}
	return apix.Principal{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Invalid authorization token"}
}

func memoryProduct(e env) *memorystore.Product {
	p := memorystore.NewProduct(memoryPages(e), crypt.New("test-encryption-secret-for-e2e-testing-32chars!"), e.Variables["OMI_MEMORY_READ_RETRY_BURST"], e.Variables["FIRESTORE_READ_LEVERS"])
	p.IndexedListReads = e.Variables["OMI_INDEXED_LIST_READS_ENABLED"] == "true"
	p.DisableOwnSensitive = e.Variables["MEMORY_OWN_SENSITIVE_ENABLED"] == "off"
	return p
}
