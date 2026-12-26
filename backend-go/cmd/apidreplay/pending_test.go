package apidreplay

import (
	"context"
	"encoding/json"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/goalstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/workstreamstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

func TestWorkstreamDetail(t *testing.T) { replayStages(t, "workstream-detail") }

func detailUnit(e env) apix.Unit {
	return workstreams.DetailUnit(workstreamstore.New(e.Docs, e.Clock, nil), goalstore.New(e.Docs, e.Clock, nil, nil).WorkstreamTasks)
}

func TestTaskStreamPatch(t *testing.T) { replayStages(t, "task-stream-patch") }

type disabledIndex struct{}

func (disabledIndex) Refresh(context.Context, apix.Call, string) {}

func TestTaskAttention(t *testing.T) { replayStages(t, "task-attention") }

func attentionUnit(e env, vars map[string]string) apix.Unit {
	s := workstreamstore.New(e.Docs, e.Clock, nil).WithAttention(workstreamstore.AttentionConfig{ExpireNonRetryable: !strings.EqualFold(strings.TrimSpace(vars["PROCESSING_ATTENTION_NON_RETRYABLE_EXPIRY_ENABLED"]), "false")})
	return workstreams.Unit(workstreams.Ports{Workstreams: s, Association: disabledIndex{}, Attention: s, Focus: s, Events: s, Checkpoints: s, Artifacts: s}, e.Clock)
}

func TestPendingWork(t *testing.T) { replayStages(t, "pending-work") }

func pendingUnit(e env, vars map[string]string) apix.Unit {
	store := workstreamstore.New(e.Docs, e.Clock, nil).WithAttention(workstreamstore.AttentionConfig{ExpireNonRetryable: !strings.EqualFold(strings.TrimSpace(vars["PROCESSING_ATTENTION_NON_RETRYABLE_EXPIRY_ENABLED"]), "false")})
	return workstreams.PendingUnit(workstreamstore.PendingWork{
		OwnershipEnabled: vars["HOME_PROCESSING_OWNERSHIP_ENABLED"],
		OwnershipUIDs:    vars["HOME_PROCESSING_OWNERSHIP_UIDS"],
		Stage:            "offline", Store: store, Redis: e.Redis, Step: func(row map[string]any, now time.Time) (string, error) {
			served, err := homeproject.ListRow(row, readmodel.ListRowInputs{Now: now})
			step, ok := served["home_step"].(string)
			if !ok {
				return "", err
			}
			return step, err
		}})
}

func seedJobs(t *testing.T, rdb *redisx.Client, raw []byte, values map[string]string) {
	t.Helper()
	var data struct {
		Given struct {
			Sets map[string]map[string]int `json:"redis_zsets"`
		} `json:"given"`
	}
	if err := json.Unmarshal(raw, &data); err != nil {
		t.Fatal(err)
	}
	for k, v := range values {
		if _, err := rdb.Do(t.Context(), "SET", k, v); err != nil {
			t.Fatal(err)
		}
	}
	for k, set := range data.Given.Sets {
		for member, score := range set {
			if _, err := rdb.Do(t.Context(), "ZADD", k, strconv.Itoa(score), member); err != nil {
				t.Fatal(err)
			}
		}
	}
}
