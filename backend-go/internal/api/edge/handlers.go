package edge

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// handlers holds the ports. Each method is one route's work after decode: call the rules
// and the ports, return a domain value or an *apix.Error. Nothing here re-validates.
type handlers struct {
	p Ports
}

func (handlers) health(context.Context, apix.Call, nothing) (nothing, error) {
	return nothing{}, nil
}

// retired answers every retired client contract (routers/retired_app_client_contracts.py:
// 25-30). The status, body and header are what released builds decode.
func (handlers) retired(context.Context, apix.Call, nothing) (nothing, error) {
	return nothing{}, &apix.Error{
		Status: 410, Reason: ReasonFeatureRetired,
		Detail: retiredWire{Error: "feature_retired"},
		Header: map[string]string{"Cache-Control": "no-store"},
	}
}

func decodeMirrorSnapshot(in apix.Input) (nothing, *apix.Error) {
	_, bad := rules.QueryInt(rules.IntParam{Name: "page_size", Default: 50}, in.Query("page_size"))
	if errs := rules.Collect(bad); errs != nil {
		return nothing{}, invalid(errs)
	}
	return nothing{}, nil
}

func decodeFrameImage(in apix.Input) (nothing, *apix.Error) {
	_, bad := rules.QueryInt(rules.IntParam{Name: "account_generation"}, in.Query("account_generation"))
	if errs := rules.Collect(bad); errs != nil {
		return nothing{}, invalid(errs)
	}
	return nothing{}, nil
}

func decodeFeed(in apix.Input) (nothing, *apix.Error) {
	_, limit := rules.QueryInt(
		rules.IntParam{Name: "limit", Default: 20, Bounded: true, Min: 1, Max: 50}, in.Query("limit"))
	if errs := rules.Collect(limit, rules.QueryString("cursor", in.Query("cursor"), 1024)); errs != nil {
		return nothing{}, invalid(errs)
	}
	return nothing{}, nil
}

// feed is the stub that keeps released clients decoding (routers/proactivity.py:35-43): no
// items, never enabled, and the server's time.
func (h handlers) feed(context.Context, apix.Call, nothing) (string, error) {
	return rules.PyISOTime(h.p.Clock.Now(), "Z"), nil
}

func decodeOutcome(in apix.Input) (string, *apix.Error) {
	errs := rules.ValidateOutcome(in.Header("Content-Type"), in.Body)
	if len(errs) == 1 && errs[0].Type == "json_invalid" {
		offset := int64(0)
		if at, isInt := errs[0].Loc[1].(int); isInt {
			offset = int64(at)
		}
		return "", apix.BadJSON(offset)
	}
	if errs != nil {
		return "", invalid(errs)
	}
	return in.Path("item_id"), nil
}

// outcome acknowledges an outcome and records nothing (routers/proactivity.py:52-54): no
// producer item remains to record against.
func (handlers) outcome(_ context.Context, _ apix.Call, itemID string) (string, error) {
	return itemID, nil
}

type flagsRequest struct {
	surface  rules.Surface
	platform string
	appBuild string
}

type flagsAnswer struct {
	state   rules.SnapshotState
	version int64
	flags   []rules.ClientFlag
}

func decodeFlags(in apix.Input) (flagsRequest, *apix.Error) {
	surfaces := rules.Surfaces()
	allowed := make([]string, len(surfaces))
	for i, s := range surfaces {
		allowed[i] = string(s)
	}
	surface, bad := rules.QueryLiteral("surface", in.Query("surface"), allowed, "")
	if errs := rules.Collect(bad); errs != nil {
		return flagsRequest{}, invalid(errs)
	}
	// Python accepts each client header only when it occurs exactly once.
	single := func(name string) string {
		values := in.HeaderValues(name)
		if len(values) != 1 {
			return ""
		}
		return values[0]
	}
	return flagsRequest{
		surface:  rules.Surface(surface),
		platform: single("X-App-Platform"),
		appBuild: single("X-App-Build"),
	}, nil
}

// flags answers from the process's snapshot of the flag store (routers/omi_flags.py:28-46).
// A snapshot that may not be served gives the contract's "store unreadable" answer: a null
// version and no flags, so each client keeps its previous source.
func (h handlers) flags(ctx context.Context, call apix.Call, req flagsRequest) (flagsAnswer, error) {
	snap := h.p.Flags.Snapshot(ctx, call)
	state := rules.ServeSnapshot(snap.Configured, snap.Loaded, snap.Age, h.p.Config.FlagsMaxAge)
	if state != rules.SnapshotLive {
		return flagsAnswer{state: state}, nil
	}
	if !rolloutHash.Available() {
		return flagsAnswer{state: rules.SnapshotUnreadable}, nil
	}
	buckets := make(map[string]float64, len(snap.Rules))
	for _, rule := range snap.Rules {
		buckets[rule.Key] = rolloutBucket(rule.Key, call.Tenant())
	}
	return flagsAnswer{state: state, version: snap.Version, flags: rules.ResolveSurface(snap.Rules, rules.ResolveRequest{
		UID: call.Tenant(), Surface: req.surface, Platform: req.platform, AppBuild: req.appBuild,
		HoldIOSMinBuild: h.p.Config.HoldIOSMinBuild, Buckets: buckets, Now: h.p.Clock.Now(),
	})}, nil
}

// flagsReason is the reason a flags answer is counted under.
func flagsReason(state rules.SnapshotState) apix.Reason {
	switch state {
	case rules.SnapshotLive:
		return apix.ReasonOK
	case rules.SnapshotUnconfigured:
		return ReasonFlagsUnconfigured
	case rules.SnapshotUnreadable:
		return ReasonFlagsUnreadable
	case rules.SnapshotStale:
		return ReasonFlagsStale
	}
	return apix.ReasonUnknown
}

type trendAnswer struct {
	category rules.TrendCategory
	topics   []rules.TrendTopic
}

// trends lists the known categories with their topics (database/trends.py:14-60). A store
// failure is a 500, never a shorter list (departure E5).
func (h handlers) trends(ctx context.Context, call apix.Call, _ nothing) ([]trendAnswer, error) {
	unreadable := &apix.Error{Status: 500, Reason: ReasonTrendsUnreadable, Detail: "Internal Server Error"}
	categories, err := h.p.Trends.Categories(ctx, call)
	if err != nil {
		return nil, unreadable
	}
	answer := make([]trendAnswer, 0, len(categories))
	for _, category := range categories {
		if !rules.KeepCategory(category) {
			continue
		}
		topics, err := h.p.Trends.Topics(ctx, call, category.ID)
		if err != nil {
			return nil, unreadable
		}
		answer = append(answer, trendAnswer{category: category, topics: rules.ShapeTopics(topics)})
	}
	return answer, nil
}

type exposition struct {
	contentType string
	body        []byte
}

// metrics serves the process's metrics. The bearer secret was checked by the route's
// verifier before this runs.
func (h handlers) metrics(ctx context.Context, call apix.Call, _ nothing) (exposition, error) {
	contentType, body, err := h.p.Metrics.Expose(ctx, call)
	if err != nil {
		return exposition{}, &apix.Error{Status: 500, Reason: ReasonMetricsUnreadable, Detail: "Internal Server Error"}
	}
	return exposition{contentType: contentType, body: body}, nil
}
