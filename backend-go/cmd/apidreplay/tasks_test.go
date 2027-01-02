package apidreplay

import (
	"encoding/json"
	"regexp"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/goalstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/stagedtaskstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/workstreamstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func taskCase(id string) bool {
	return strings.HasPrefix(id, "pending-work-") || strings.HasPrefix(id, "staged-promote-") || strings.HasPrefix(id, "staged-writes-") || strings.HasPrefix(id, "candidate-") || strings.HasPrefix(id, "task-context-") || strings.HasPrefix(id, "workstream-detail-") || strings.HasPrefix(id, "work-intents-") || strings.HasPrefix(id, "task-attribution-")
}

func TestTaskAttributionPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "task-attribution"), func(_ *testing.T, e env) apix.Unit {
		return taskintegrations.AttributionUnit(taskintegrationsstore.New(e.Docs, taskintegrationsstore.Subjects{}, nil, nil), e.Clock)
	})
}

func TestWorkstreamDetailPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "workstream-detail"), func(_ *testing.T, e env) apix.Unit {
		return workstreams.DetailUnit(workstreamstore.New(e.Docs, e.Clock, nil).Detail(goalstore.WorkstreamTasks))
	})
}

func TestWorkIntentsPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "work-intents"), func(_ *testing.T, e env) apix.Unit {
		items := actionitemstore.New(e.Docs, e.Redis, nil, e.Clock, actionitemstore.Config{})
		return workstreams.IntentUnit(workstreamstore.Intents{Store: workstreamstore.New(e.Docs, e.Clock, nil), Items: items.Invalidator()})
	})
}

// Compare fresh cache versions by the keys that issue them, including any
// references to the same version in a negative-cache key.
func taskVersions(t *testing.T, entries any) any {
	t.Helper()
	encoded := compact(t, entries)
	token := regexp.MustCompile("^[a-f0-9]{32}$")
	for key, v := range asObject(entries) {
		if !strings.HasPrefix(key, "external-action-items:") && !strings.HasPrefix(key, "fsr:") && !strings.HasPrefix(key, "staged-promote-empty:") {
			continue
		}
		if value, ok := asObject(v)["value"].(string); ok && token.MatchString(value) {
			encoded = strings.ReplaceAll(encoded, value, "version-"+hashHex(key))
		}
	}
	var out any
	if err := json.Unmarshal([]byte(encoded), &out); err != nil {
		t.Fatal(err)
	}
	return out
}

func promoter(t *testing.T, e env) stagedtaskstore.Promoter {
	t.Helper()
	s, err := stagedtaskstore.NewResolution(e.Docs, e.Redis, e.Clock)
	if err != nil {
		t.Fatal(err)
	}
	items := actionitemstore.New(e.Docs, e.Redis, nil, e.Clock, actionitemstore.Config{})
	flag, set := e.Variables["ACTION_ITEM_REMINDER_REDESIGN_ENABLED"]
	return stagedtaskstore.Promoter{
		ResolutionStore: s, Items: items.Invalidator(),
		RemindersDisabled: stagedtaskstore.ReminderPolicyDisabled(flag, set),
		EmptyTTL:          stagedtaskstore.PromotionTTL(e.Variables["OMI_STAGED_TASK_PROMOTE_EMPTY_CACHE_ENABLED"], e.Variables["OMI_STAGED_PROMOTE_LONG_TTL_ENABLED"]),
	}
}

func TestTaskContextPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "task-context"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		return taskintegrations.ContextUnit(taskintegrationsstore.New(e.Docs, taskintegrationsstore.Subjects{}, promoter(t, e), nil), e.Clock)
	})
}

func TestCandidateReadsPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "candidate-reads"), candidateReadsUnit)
}

func TestStagedWritesPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "staged-writes"), func(t *testing.T, e env) apix.Unit { t.Helper(); return stagedtasks.WritesUnit(promoter(t, e)) })
}

func TestStagedPromotePython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "staged-promote"), func(t *testing.T, e env) apix.Unit { t.Helper(); return stagedtasks.PromotionUnit(promoter(t, e)) })
}

func TestCandidateCreatePython(t *testing.T) {
	t.Parallel()
	for _, name := range []string{"candidate-create", "candidate-summary", "candidate-accept", "candidate-retry", "candidate-validation", "candidate-fields", "candidate-wire", "candidate-due"} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			replay(t, unpackCases(t, name), func(t *testing.T, e env) apix.Unit {
				t.Helper()
				store := promoter(t, e)
				unit := stagedtasks.CreateUnit(store)
				unit.Routes = append(unit.Routes, stagedtasks.AcceptanceRoute(store))
				return unit
			})
		})
	}
}

func TestPendingWorkPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "pending-work"), func(_ *testing.T, e env) apix.Unit {
		vars := e.Variables
		store := workstreamstore.New(e.Docs, e.Clock, nil).WithAttention(workstreamstore.AttentionConfig{ExpireNonRetryable: !strings.EqualFold(strings.TrimSpace(vars["PROCESSING_ATTENTION_NON_RETRYABLE_EXPIRY_ENABLED"]), "false")})
		pending := workstreamstore.PendingWork{OwnershipEnabled: vars["HOME_PROCESSING_OWNERSHIP_ENABLED"], OwnershipUIDs: vars["HOME_PROCESSING_OWNERSHIP_UIDS"], Stage: "offline", Store: store, Redis: e.Redis}
		if homeproject.StepEnabled(vars) {
			pending.Step = func(row map[string]any, now time.Time) (string, error) {
				served, err := homeproject.ListRow(row, readmodel.ListRowInputs{Config: vars, Now: now})
				step, ok := served["home_step"].(string)
				if !ok {
					return "", err
				}
				return step, err
			}
		}
		return workstreams.PendingUnit(pending)
	})
}

func taskSourceVersions(docs any) {
	uuid := regexp.MustCompile("^[a-f0-9]{12}4[a-f0-9]{3}[89ab][a-f0-9]{15}$")
	for path, doc := range asObject(docs) {
		if strings.Contains(path, "/conversations/") {
			fields := asObject(asObject(doc)["fields"])
			version := asObject(fields["home_source_version"])
			if value, ok := version["stringValue"].(string); ok && uuid.MatchString(value) {
				version["stringValue"] = "<source-version>"
			}
		}
	}
}

func candidateReadsUnit(t *testing.T, e env) apix.Unit {
	t.Helper()
	u, err := stagedtasks.Unit(stagedtaskstore.New(e.Docs), e.Clock)
	if err != nil {
		t.Fatal(err)
	}
	return u
}
