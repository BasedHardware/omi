package apidreplay

import (
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/reviewwire"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestOpenLoops(t *testing.T)            { replayReview(t, "open-loops") }
func TestEntityPages(t *testing.T)          { replayReview(t, "entity-pages") }
func TestConversationEntities(t *testing.T) { replayReview(t, "conversation-entities") }

func replayReview(t *testing.T, unit string) {
	t.Helper()
	records := pythonRecords(t)
	replay(t, "testdata/"+unit, func(t *testing.T, e env) apix.Unit {
		t.Helper()
		enabled := strings.EqualFold(strings.TrimSpace(e.Variables["REVIEW_SURFACE_MODE"]), "on")
		loops := review.OpenLoopsEnabled(e.Variables["OPEN_LOOPS_ENABLED"])
		limit, err := strconv.Atoi(e.Variables["OMI_LIST_READ_MAX_DOCUMENTS"])
		if err != nil {
			limit = 25000
		}
		budget := 24 * time.Second
		if seconds, err := strconv.ParseFloat(e.Variables["OMI_LIST_READ_BUDGET_SECONDS"], 64); err == nil {
			budget = time.Duration(seconds * float64(time.Second))
		}
		reader := reviewwire.Reader(e.Docs, e.Clock, "apidreplay-secret-0123456789abcdef0123", limit, budget)
		if unit == "entity-pages" {
			return review.Pages(reader.WithAudience(func(key string) string { return e.Variables[key] }), enabled)
		}
		return review.Unit(reader, enabled, loops)
	}, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}
