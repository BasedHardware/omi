package main

import (
	"context"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/desktop"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func combine(a, b apix.Unit) apix.Unit {
	if a.Name != b.Name {
		panic("different unit names")
	}
	a.Routes = append(a.Routes, b.Routes...)
	for _, r := range b.Reasons {
		if !slices.Contains(a.Reasons, r) {
			a.Reasons = append(a.Reasons, r)
		}
	}
	return a
}

func checked(u apix.Unit, err error) apix.Unit {
	if err != nil {
		panic(err)
	}
	return u
}

// These factories bind only stateless local reads. They do no I/O. The
// declaration pass discards the closures. Selection runs the chosen factories
// again for their bindings after validating the entire allowlist.
func readSources() []func() apix.Unit {
	c := clock.System{}
	return []func() apix.Unit{
		func() apix.Unit {
			a := actionitemsReads{}
			return checked(actionitems.ReadOnly(a, a, a, a, c))
		},
		func() apix.Unit {
			return appscatalog.Unit(appscatalog.Ports{Viewer: appscatalogReads{}, Signals: appscatalogReads{}})
		},
		func() apix.Unit { return chatsessions.Unit(chatsessionsReads{}, chatsessionsReads{}) },
		func() apix.Unit { return conversations.Unit(conversationsReads{}, c) },
		func() apix.Unit {
			return checked(desktop.New(desktop.Config{}, desktopReads{}, func(string) bool { return false }))
		},
		func() apix.Unit {
			return edge.Unit(edge.Ports{Flags: edgeReads{}, Trends: edgeReads{}, Metrics: edgeReads{}, Clock: c})
		},
		func() apix.Unit {
			return entitlements.Unit(entitlements.Ports{Store: entitlementsReads{}, Clock: c})
		},
		func() apix.Unit {
			return folders.Unit(folders.Ports{Folders: foldersReads{}, Views: foldersReads{}, Clock: c})
		},
		func() apix.Unit { return checked(goals.Unit(goalsReads{})) },
		func() apix.Unit { return insights.Unit(insightsReads{}) },
		func() apix.Unit { return memories.Unit(memoriesReads{}) },
		func() apix.Unit {
			return phonecalls.Unit(phonecalls.Ports{
				Numbers: phonecallsReads{}, Usage: phonecallsReads{}, Entitlements: phonecallsReads{}, Overrides: phonecallsReads{}, Clock: c,
			})
		},
		func() apix.Unit {
			return combine(review.Unit(reviewReads{}, true, true), review.ChangesUnit(reviewReads{}, reviewReads{}, true, true))
		},
		func() apix.Unit {
			return screenframes.Unit(screenframes.Ports{
				Activity: screenframesReads{}, Requests: screenframesReads{}, Promotions: screenframesReads{}, Screenshots: screenframesReads{}, Objects: screenframesReads{},
			})
		},
		func() apix.Unit { return checked(stagedtasks.Unit(stagedtasksReads{}, c)) },
		func() apix.Unit {
			r := telemetryReads{}
			return checked(telemetry.ReadOnly(r, r, r, r, telemetry.Config{}, c))
		},
		func() apix.Unit {
			r := updatesReads{}
			return checked(updates.ReadOnly(r, r, r, noNotices{}, c))
		},
		func() apix.Unit {
			return combine(usercontent.Unit(usercontent.Ports{
				Ratings: usercontentReads{}, Recaps: usercontentReads{}, People: usercontentReads{},
			}, c), usercontent.SliceBUnit(nil, usercontentReads{}))
		},
		func() apix.Unit { return users.Unit(users.Ports{Store: usersReads{}, Clock: c}) },
		func() apix.Unit { return workstreams.Unit(workstreamPorts(), c) },
	}
}

func workstreamPorts() workstreams.Ports {
	return workstreams.Ports{Focus: workstreamsReads{}, Events: workstreamsReads{}, Checkpoints: workstreamsReads{}, Artifacts: workstreamsReads{}}
}

// registeredUnits is the local D4 proof. The Candidate listener never
// selects this registry. No full-mode constructor is supplied.
func registeredUnits() registry {
	var reg registry
	for _, source := range readSources() {
		u := source().PureReads()
		for i := range u.Routes {
			r := &u.Routes[i]
			r.Handle, r.Verify = nil, nil
			applyReadPolicy(r)
		}
		reg = append(reg, UnitDescriptor{
			Declaration: u, Mode: ModeReadOnly,
			Build: func(context.Context) (map[RouteKey]Binding, error) {
				bindings := make(map[RouteKey]Binding)
				for _, r := range source().PureReads().Routes {
					bindings[RouteKey{r.Method, r.Pattern}] = Binding{Handle: r.Handle, Verify: r.Verify}
				}
				return bindings, nil
			},
		})
	}
	return reg
}

// The shared manifest narrows these routes to Firebase even where the
// standalone unit also accepts impersonation. Match exact method and path.
func applyReadPolicy(r *apix.Route) {
	key := r.Method + " " + r.Pattern
	switch key {
	case "GET /v1/conversations/{conversation_id}/action-items/count",
		"GET /v2/desktop/messages/reconcile",
		"GET /v1/conversations/{conversation_id}/photos",
		"GET /v1/jit/knowledge-ledger/prompt-snapshot",
		"GET /v1/jit/knowledge-ledger/mirror-snapshot",
		"GET /v1/jit/rollout-decision",
		"GET /v1/jit/trigger-snapshot",
		"POST /v1/jit/trigger-feedback",
		"POST /v1/jit/proactivity/reservations",
		"POST /v3/memories/{memory_id}/use",
		"GET /v1/frame-requests/temporary/{request_id}/image",
		"GET /v1/goals/canonical/list",
		"GET /v1/goals/{goal_id}",
		"GET /v1/goals/{goal_id}/detail",
		"GET /v1/goals/{goal_id}/progress-events",
		"GET /v1/knowledge-graph/canonical",
		"GET /v1/frame-requests/status/{request_id}",
		"GET /v1/conversations/{conversation_id}/photos/{photo_id}/image",
		"GET /v1/screen-frame-egress/settings",
		"GET /v1/conversations/{conversation_id}/screenshots",
		"POST /v1/action-items/restore-legacy-conversation-items",
		"GET /v1/candidates",
		"GET /v1/candidates/control",
		"GET /v1/candidates/{candidate_id}",
		"POST /v1/candidates/migrate-staged",
		"GET /v1/workstreams/{workstream_id}/events",
		"GET /v1/workstreams/{workstream_id}/checkpoints",
		"GET /v1/workstreams/{workstream_id}/artifacts":
		r.Policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	}
	switch key {
	case "GET /v2/desktop/messages/reconcile", "GET /v1/users/daily-summaries/search":
		r.Policy.DataDomain = apix.DomainConversations
	case "GET /v1/conversations/{conversation_id}/photos":
		r.Policy.DataDomain = apix.DomainUserProfile
	case "GET /v1/knowledge-graph/canonical":
		r.Policy.RateLimit.Outage = apix.OutageRefuse
	case "POST /v1/jit/trigger-feedback":
		r.Policy.RateLimit = retiredLimit("memories:modify", apix.OutageAllow)
	case "POST /v3/memories/{memory_id}/use":
		r.Policy.RateLimit = retiredLimit("memories:modify", apix.OutageRefuse)
	case "POST /v1/jit/proactivity/reservations":
		r.Policy.RateLimit = retiredLimit("agent:execute_tool", apix.OutageAllow)
	case "GET /v1/frame-requests/temporary/{request_id}/image":
		r.Policy.RateLimit = retiredLimit("frame_requests:read", apix.OutageAllow)
	}
}

func retiredLimit(name string, outage apix.RateOutage) apix.RateLimit {
	return apix.RateLimit{Name: name, Subject: apix.SubjectUID, Max: 120, Window: time.Hour, Outage: outage, RouteLocalOutage: name == "memories:modify"}
}
