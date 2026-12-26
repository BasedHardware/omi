package authfences

import (
	"context"
	"strconv"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/authfences/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestBYOKCacheEvictsLeastRecentlyUsed(t *testing.T) {
	t.Parallel()
	reads := map[string]int{}
	store := readState(func(_ context.Context, live docstore.Live) (rules.State, error) {
		reads[live.Tenant()]++
		return rules.State{}, nil
	})
	reg := prometheus.NewRegistry()
	fence, err := NewBYOK(store, "", clock.Fixed{T: fixedNow()}, reg)
	if err != nil {
		t.Fatal(err)
	}
	admit, err := fence.For("GET", validatePath, apix.Policy{Auth: []apix.AuthClass{apix.AuthFirebaseUser}})
	if err != nil || admit == nil {
		t.Fatalf("could not bind user route: %v", err)
	}
	input := apix.Input{Header: byokHeaders(openaiFixture).Get}
	request := func(i int) {
		uid := "uid-test-cache-" + strconv.Itoa(i)
		_, refusal := admit(t.Context(), apix.Principal{Tenant: uid, Class: apix.AuthFirebaseUser}, input)
		if refusal != nil {
			t.Fatalf("fence refused unused enrolment: %v", refusal)
		}
	}
	for i := range 1024 {
		request(i)
	}
	request(0)
	request(1024)
	request(0)
	wantMetric(t, reg, "apid_byok_cache_evictions_total", "", 1)
	request(1)
	if reads["uid-test-cache-0"] != 1 || reads["uid-test-cache-1"] != 2 {
		t.Fatal("cache evicted the recently touched enrolment or retained the least recent one")
	}
}
