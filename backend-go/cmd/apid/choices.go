package main

import (
	"os"
	"strings"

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
	authority := convwritestore.Budget{Polls: p, Enabled: strings.EqualFold(os.Getenv("HELD_CONTENT_ENABLED"), "true"), Stage: strings.ToLower(strings.TrimSpace(stage)), Fallback: os.Getenv("HELD_CONTENT_COHORT")}
	return userstail.BudgetUnit(userstail.Ports{Clock: clk, Data: userstailstore.Store{Docs: b.docs, Clock: clk}, Budget: authority}), nil
}

func (b *batch) flagExperiments() (apix.Unit, error) {
	return edge.ExperimentUnit(b.flags, edgestore.Arms{Docs: b.docs}, clock.System{}), nil
}
