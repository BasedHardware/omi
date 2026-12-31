package main

import (
	"cmp"
	"context"
	"os"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/apid/livepoll"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/convwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/userstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

func (b *batch) calendarMeetings() (apix.Unit, error) {
	return integrationstail.MeetingUnit(integrationstailstore.Store{Docs: b.docs}, clock.System{}), nil
}

func (b *batch) budgetChoice() (apix.Unit, error) {
	clk := clock.System{}
	p := livepoll.New(b.docs, b.redis, clk, crypt.New(b.secret), os.LookupEnv, b.observeDamage)
	p.SetUsagePlane(b.primary.Project, b.primary.Database)
	stage, ok := os.LookupEnv("OMI_ENV_STAGE")
	if !ok {
		stage = "local"
	}
	authority := convwritestore.Budget{Polls: p, Enabled: strings.EqualFold(os.Getenv("HELD_CONTENT_ENABLED"), "true"), Fallback: os.Getenv("HELD_CONTENT_COHORT"), Stage: strings.ToLower(strings.TrimSpace(stage))}
	// config/stt_provider_policy.py excludes Deepgram Cloud from streaming.
	authority.DeepgramStreaming = false
	if strings.EqualFold(strings.TrimSpace(os.Getenv("CLOUD_ADMISSION_GATE_ENABLED")), "true") && b.flags != nil {
		authority.Admission = func(ctx context.Context, c apix.Call) (bool, bool) {
			return edge.CloudAdmission(b.flags.Snapshot(ctx, c), c.Tenant())
		}
	}
	return userstail.BudgetUnit(userstail.Ports{Clock: clk, Data: userstailstore.Store{Docs: b.docs, Clock: clk}, Budget: authority}), nil
}

func (b *batch) flagExperiments() (apix.Unit, error) {
	arms := edgestore.Arms{Docs: b.docs}
	if b.docs != nil {
		token := strings.TrimSpace(cmp.Or(os.Getenv("POSTHOG_EXPERIMENT_CAPTURE_TOKEN"), os.Getenv("POSTHOG_PRODUCT_CAPTURE_TOKEN"), os.Getenv("POSTHOG_PROJECT_API_KEY"), os.Getenv("POSTHOG_API_KEY")))
		if strings.HasPrefix(token, "phc_") {
			host := cmp.Or(os.Getenv("POSTHOG_HOST"), "https://us.i.posthog.com")
			client, err := httpx.New(host, 0, 2*time.Second, clock.System{})
			if err != nil {
				return apix.Unit{}, err
			}
			b.experimentClient = client
			events := edgestore.ExperimentEvents{Client: client, Token: token, Stage: cmp.Or(os.Getenv("OMI_ENV_STAGE"), os.Getenv("ENVIRONMENT"), "unknown"), Internal: os.Getenv("POSTHOG_INTERNAL_UIDS"), Tests: os.Getenv("POSTHOG_TEST_UIDS")}
			arms.Expose = events.Capture
		}
	}
	return edge.ExperimentUnit(b.flags, arms, clock.System{}), nil
}
