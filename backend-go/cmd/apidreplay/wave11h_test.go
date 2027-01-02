package apidreplay

import (
	"context"
	"math/big"
	"slices"
	"strings"
	"testing"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/cmd/apid/reviewwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/memorystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pipelinehttpstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/stagedtaskstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/workstreamstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestWave11H(t *testing.T) {
	t.Parallel()
	records := pythonRecords(t)
	for _, tc := range []struct {
		name  string
		mount build
	}{
		{"items", wave11HItems},
		{"candidates", func(t *testing.T, e env) apix.Unit {
			t.Helper()
			store, err := stagedtaskstore.NewResolution(e.Docs, e.Redis, e.Clock)
			if err != nil {
				t.Fatal(err)
			}
			u, err := stagedtasks.WithResolution(candidateReadsUnit(t, e), store)
			if err != nil {
				t.Fatal(err)
			}
			return u
		}},
		{"staged", candidateReadsUnit},
		{"chat", chatSessionsUnit},
		{"stats", chatSessionsUnit},
		{"imports", func(t *testing.T, e env) apix.Unit {
			t.Helper()
			store, err := integrationsstore.New(e.Docs, e.Redis)
			if err != nil {
				t.Fatal(err)
			}
			return integrations.UserUnit(integrationsstore.Bind(store, nil, integrationsstore.ChannelConfig{}, integrationsstore.Views{}))
		}},
		{"apps", func(_ *testing.T, e env) apix.Unit {
			s := appsstore.New(e.Docs, e.Redis, e.Clock)
			return appscatalog.Unit(appscatalog.Ports{Catalog: s, Viewer: s, Signals: s, Creators: s})
		}},
		{"review", func(_ *testing.T, e env) apix.Unit {
			on := e.Variables["REVIEW_SURFACE_MODE"] == "on"
			u := review.Unit(reviewstore.New(e.Docs, e.Clock, pageSecret, nil), on, func() bool { return review.OpenLoopsEnabled(e.Variables["OPEN_LOOPS_ENABLED"]) })
			changes := review.ChangesUnit(reviewwire.Changes(e.Docs, e.Clock, pageSecret), reviewstore.NewSpaces(nil, nil, e.Clock), on, false)
			u.Routes = append(u.Routes, changes.Routes...)
			u.Reasons = review.Reasons()
			return u
		}},
		{"memories", func(_ *testing.T, e env) apix.Unit { return memories.Unit(memorystore.New(e.Docs)) }},
		{"workstreams", func(_ *testing.T, e env) apix.Unit {
			s := workstreamstore.New(e.Docs, e.Clock, func() (string, error) { return mutationID(e), nil })
			return workstreams.Unit(workstreams.Ports{Focus: s, Attention: s, Events: s, Checkpoints: s, Artifacts: s, Workstreams: s, Association: wave11HIndex{}}, e.Clock)
		}},
		{"presence", func(_ *testing.T, e env) apix.Unit {
			u := pipelinehttp.Unit(pipelinehttp.Ports{Store: pipelinehttpstore.Store{DB: e.Docs, Redis: e.Redis}})
			u.Name = "task-presence"
			u.Routes = slices.DeleteFunc(u.Routes, func(r apix.Route) bool { return r.Pattern != "/v1/conversations/task-presence" })
			return u
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			replay(t, "testdata/wave11h-"+tc.name, tc.mount, func(d *apitest.Deps) { d.RecordsActivity = records })
		})
	}
}

// The external association index stays offline during replay.
type wave11HIndex struct{}

func (wave11HIndex) Refresh(context.Context, apix.Call, string) {}

func wave11HItems(t *testing.T, e env) apix.Unit {
	t.Helper()
	// Exercise durable admission and activation without running delivery workers.
	jobs := queuetest.Open(t, queuetest.Policy(), actionitemstore.EffectsDeclaration())
	s := actionitemstore.New(e.Docs, e.Redis, jobs.Store, e.Clock, actionitemstore.Config{
		SourceLinks: true,
		NewID:       func() (string, error) { return wave11HDocumentID(e), nil },
	})
	type searchPort = actionitems.Search
	var unused struct {
		searchPort
		actionitems.Directory
		actionitems.Throttle
	}
	u, err := actionitems.Unit(actionitems.Ports{
		Reader: s, Conversations: s, Writer: s, Cache: s, Shares: s, Links: s,
		Search: unused, Directory: unused, Throttle: unused,
	}, actionitems.Config{
		Clock: e.Clock, ShareBaseURL: actionitems.DefaultShareBaseURL,
		ListBudget: actionitems.DefaultListBudget, ListMaxDocuments: actionitems.DefaultListMaxDocuments,
	})
	if err != nil {
		t.Fatal(err)
	}
	return u
}

// Both create requests allocate one document. Match recording_setup.seed_ids,
// which takes the full shifted UUID modulo 62 at each position.
func wave11HDocumentID(e env) string {
	const alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
	id := uuid.MustParse(mutationID(e))
	n := new(big.Int).SetBytes(id[:])
	var b strings.Builder
	for range 20 {
		b.WriteByte(alphabet[new(big.Int).Mod(n, big.NewInt(62)).Int64()])
		n.Rsh(n, 6)
	}
	return b.String()
}
