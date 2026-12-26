// Package livepoll shares apid's live card wiring with the Python corpus replay.
package livepoll

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homemode"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/convwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// New binds the same admission and row projections for apid and corpus replay.
func New(docs *docstore.Store, redis *redisx.Client, clk clock.Clock, codec crypt.Codec, cfg conversationviews.ListConfig, stage string) *convwritestore.Store {
	s := &convwritestore.Store{Docs: docs, Redis: redis, Clock: clk, Experiment: cfg.ExperimentEnabled}
	zones := rowfacts.NewZoneCache(4096)
	s.Stage = stage
	bindTasks(s)
	bindSearch(s, codec, zones)
	bindHome(s, codec, cfg)
	bindStatus(s, codec, zones)
	bindFinish(s)
	s.ShareRow = func(tx docstore.TenantReadTx, uid, id string) (map[string]any, error) {
		row, err := resolveRow(tx, uid, id, clk.Now(), false)
		if err != nil {
			return nil, err
		}
		return prepare(tx, uid, row, clk, codec, zones)
	}
	s.JobID = func(uid, id string, rev int64) string {
		return finalization.JobID(finalization.Ref{Owner: uid, ID: id}, rev)
	}
	cfg.Zones = zones
	bindWait(s, cfg, codec, zones)
	s.ReadEdit, s.StageEdit = editReader(clk, codec, zones), stageEdit
	s.Prepare = func(tx docstore.TenantReadTx, uid string, now time.Time, data map[string]any) (map[string]any, error) {
		facts := rowfacts.New(tx, uid, codec, clk, zones, nil)
		row, _, err := rowprep.Prepare(readmodel.Stored{Fields: data}, readmodel.Transcript{Outcome: "empty"}, uid, codec, nil, facts, now)
		return row, err
	}
	// A positive marker written on this request takes precedence over an earlier cached miss.
	caches := map[[2]bool]*homemode.Caches{}
	for _, b := range []bool{false, true} {
		for _, v := range []bool{false, true} {
			caches[[2]bool{b, v}] = homemode.NewCaches()
		}
	}
	exists := homemode.RedisExists(redis)
	s.Admission = func(ctx context.Context, tx docstore.TenantReadTx, uid string, now time.Time, beta, capable, holdout bool) (bool, bool) {
		env := func(key string) (string, bool) {
			if key == homemode.EnvV3Holdout && !holdout {
				return "off", true
			}
			return cfg.Env(key)
		}
		seen := func(ctx context.Context, key string) (bool, error) {
			if beta && key == "episodes:client_seen:"+uid || capable && key == "conversations_v3:client_capable:"+uid {
				return true, nil
			}
			return exists(ctx, key)
		}
		facts := homemode.ReadFacts(ctx, tx, seen, caches[[2]bool{beta, capable}], readmodel.ListRequest{Owner: uid, Now: now, Statuses: []string{"processing", "completed"}}, env)
		return facts.V3, facts.HeldOut
	}
	return s
}

// EpisodeFence runs the router dependency after authentication but before the two
// POST limits. A refused request still marks a beta client and increments the metric.
type EpisodeFence struct {
	Store  *convwritestore.Store
	Finish apix.Fence
}

// Name identifies this dependency in mount diagnostics.
func (*EpisodeFence) Name() string { return "episode_admission" }

// For binds provider enrollment only on the durable handoff route.
func (f *EpisodeFence) For(method, pattern string, policy apix.Policy) (apix.Admit, error) {
	if pattern == "/v1/conversations/{conversation_id}/finalize" && f.Finish != nil {
		return f.Finish.For(method, pattern, policy)
	}
	if pattern != "/v1/home/feed" && pattern != "/v1/episodes" && !strings.HasPrefix(pattern, "/v1/episodes/") {
		var skip apix.Admit
		return skip, nil
	}
	return func(ctx context.Context, p apix.Principal, in apix.Input) (apix.Principal, *apix.Error) {
		label := strings.ToLower(strings.TrimSpace(in.Header("X-Omi-App-Channel")))
		if label != "beta" && label != "store" {
			label = "unknown"
		}
		if err := f.Store.Episode(ctx, p.Tenant, pattern, label, strings.TrimSpace(in.Header("X-App-Build"))); err != nil {
			return p, &apix.Error{Status: 500, Reason: "episodes_unavailable", Detail: "Internal Server Error"}
		}
		return p, nil
	}, nil
}

func bindTasks(s *convwritestore.Store) {
	tasks := actionitemstore.New(s.Docs, s.Redis, nil, s.Clock, actionitemstore.Config{})
	s.BeginTask = tasks.Invalidator().Begin
	s.TaskIDs = func(ctx context.Context, c apix.Call, id string) (map[string][]string, error) {
		res, err := tasks.List(ctx, c, actionitemstore.ListQuery{ConversationID: &id})
		if err != nil {
			return nil, err
		}
		ids := map[string][]string{}
		for _, row := range res.Rows {
			if desc, ok := row.Fields["description"].(string); ok {
				ids[desc] = append(ids[desc], row.ID)
			}
		}
		return ids, nil
	}
}
