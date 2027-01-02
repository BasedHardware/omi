package apidreplay

import (
	"context"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/apid/reviewwire"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestEntityPages(t *testing.T) {
	t.Parallel()
	t.Helper()
	records := pythonRecords(t)
	replay(t, unpackCases(t, "entity-pages"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		enabled := strings.EqualFold(strings.TrimSpace(e.Variables["REVIEW_SURFACE_MODE"]), "on")
		limit, err := strconv.Atoi(e.Variables["OMI_LIST_READ_MAX_DOCUMENTS"])
		if err != nil {
			limit = 25000
		}
		budget := 24 * time.Second
		if seconds, err := strconv.ParseFloat(e.Variables["OMI_LIST_READ_BUDGET_SECONDS"], 64); err == nil {
			budget = time.Duration(seconds * float64(time.Second))
		}
		reader := reviewwire.Reader(e.Docs, e.Clock, pageSecret, limit, budget)
		if payload := e.Variables["PARITY_HISTORY_PAYLOAD"]; payload != "" {
			reader.PageHistory = reviewwire.History(e.Clock, "")
			reader.HistoryPayload = func(context.Context, apix.Call) (string, bool) { return payload, true }
		}
		// Exercise historical audience settings offline, including non-production percentages.
		percent := 100
		if raw, ok := e.Variables["DREAM_AGENT_PAID_PERCENT"]; ok {
			n, parseErr := strconv.Atoi(strings.TrimSpace(raw))
			if parseErr != nil {
				n = 0
			}
			percent = n
		}
		// Python defaults an absent policy to all. A deployed Go page requires an explicit policy.
		getenv := func(key string) string {
			value, ok := e.Variables[key]
			if key == "DREAM_AGENT_ELIGIBILITY" && !ok {
				return "all"
			}
			return value
		}
		return review.Pages(reader.WithAudience(getenv, percent), enabled)
	}, func(deps *apitest.Deps) {
		deps.RecordsActivity = records
		deps.Auth = make(apix.Authenticators)
		deps.Auth[apix.AuthFirebaseUser] = memoryIdentity{}
	})
}
