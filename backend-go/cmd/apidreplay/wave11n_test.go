package apidreplay

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/entitlementstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/phonecallstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/screenframestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestWave11N(t *testing.T) {
	t.Parallel()
	records := pythonRecords(t)
	for _, tc := range []struct {
		name  string
		mount build
	}{
		{"screens", tspScreenUnit},
		{"requests", wave11NRequests},
		{"announcements", telemetryReplayUnit},
		{"changelogs", telemetryReplayUnit},
		{"ops", telemetryReplayUnit},
		{"phone", wave11NPhone},
		{"registry", wave11NUpdates},
		{"desktop", wave11NUpdates},
		{"firmware", wave11NUpdates},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			replay(t, "testdata/wave11n-"+tc.name, tc.mount, func(d *apitest.Deps) { d.RecordsActivity = records })
		})
	}
}

func wave11NUpdates(t *testing.T, e env) apix.Unit {
	t.Helper()
	var c parityCase
	if err := json.Unmarshal(e.Raw, &c); err != nil {
		t.Fatal(err)
	}
	for key := range c.Given.Redis {
		t.Cleanup(func() {
			if _, err := e.Redis.Del(context.Background(), key); err != nil {
				t.Error(err)
			}
		})
	}
	// The oracle seeds the GitHub release cache. Fail on any provider request.
	github := providerPages(t, clock.Fixed{T: e.Clock.Now()}, nil)
	lists, err := updatesstore.NewReleaseLists(e.Redis, github, e.Clock, "", nil)
	if err != nil {
		t.Fatal(err)
	}
	docs := updatesstore.NewDocuments(e.Docs)
	unit, err := updates.Unit(updates.Ports{
		Registry: docs, Releases: lists, Pointers: noUpdates{}, Previews: docs, Policies: docs,
		Notices: noUpdatesNotice{}, Clock: e.Clock, Mode: updates.PointersLegacy,
	})
	if err != nil {
		t.Fatal(err)
	}
	return unit
}

// Match apid’s disabled Twilio signer. The number checks resolve locally.
type wave11NSigner struct{}

func (wave11NSigner) ValidSignature(map[string]string, string) bool { return false }
func (wave11NSigner) AccessToken(string, time.Time) (string, error) {
	return "", errors.New("telephony disabled")
}

func wave11NPhone(_ *testing.T, e env) apix.Unit {
	s := phonecallstore.New(e.Docs, crypt.New(corpusKey), func() (string, error) { return mutationID(e), nil })
	return phonecalls.Unit(phonecalls.Ports{
		Signer: wave11NSigner{}, Numbers: s, Claims: s, Overrides: s,
		Usage:        phonecallstore.NewUsage(e.Redis),
		Entitlements: entitlementstore.NewPlans(e.Docs, e.Clock, entitlementstore.PlanConfig{}),
		Clock:        e.Clock,
	})
}

func wave11NRequests(_ *testing.T, e env) apix.Unit {
	s := screenframestore.Store{Docs: e.Docs, Clock: e.Clock, Codec: crypt.New(corpusKey)}
	return screenframes.Unit(screenframes.Ports{Activity: s, Requests: s, Promotions: s, Screenshots: s, Objects: screenframestore.NewMemoryObjects(e.Clock), NewID: rand.Text})
}
