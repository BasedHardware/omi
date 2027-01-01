// Package livepoll binds live window reads to the existing conversation read model.
package livepoll

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homemode"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/convwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// New uses the list's cohort rules without consulting the Home index.
func New(docs *docstore.Store, redis *redisx.Client, clk clock.Clock, codec crypt.Codec, lookup func(string) (string, bool), onDamage func()) *convwritestore.Polls {
	s := &convwritestore.Polls{OpenGist: codec.Open, Docs: docs, Redis: redis, Clock: clk}
	launch, _ := lookup("SUBSCRIPTION_LAUNCH_DATE")
	if date, err := time.Parse("2006-1-2", launch); err == nil && date.Year() > 0 {
		s.SubscriptionLaunch = date
	}
	levers, _ := lookup("FIRESTORE_READ_LEVERS")
	epoch, set := lookup("FSR_USAGE_MONTH_TOTAL_EPOCH")
	if !set {
		epoch = "v1"
	}
	s.ConfigureUsage(levers, epoch)
	zones := rowfacts.NewZoneCache(4096)
	s.ReadEdit = editReader(clk, codec, zones)
	reads, _ := lookup("GO_RECORDING_STATE_READS")
	renderer := cardRenderer{onDamage: onDamage, home: readmodel.HomeConfig{"GO_RECORDING_STATE_READS": reads}}
	s.StageEdit, s.Render, s.Allowed, s.Hidden = stageEdit, renderer.renderCard, allowed, hidden
	enabled := func(name string) bool {
		mode, _ := lookup(name)
		switch strings.ToLower(strings.TrimSpace(mode)) {
		case "off", "false", "0", "no":
			return false
		default:
			return true
		}
	}
	s.SupportCredit = enabled("SUPPORT_TRANSCRIPTION_CREDIT_ENABLED")
	s.Repeats = enabled("CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE")
	s.SkipDirty = enabled("HOME_RECEIPT_KNOWN_DIRTY_SKIP")
	reviewers, _ := lookup("MARKETPLACE_APP_REVIEWERS")
	s.Reviewers = map[string]bool{}
	for id := range strings.SplitSeq(reviewers, ",") {
		s.Reviewers[strings.TrimSpace(id)] = true
	}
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
			return lookup(key)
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
