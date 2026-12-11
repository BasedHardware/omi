package telemetry

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Body bounds. A route whose contract has its own "too large" response is given twice the
// contract's limit by the shell, so the unit answers with the contract's body up to there.
const (
	kib          = 1024
	smallBody    = 16 * kib
	documentBody = 256 * kib
)

// userPolicy is a route for the signed-in app user: both user mechanisms, the deletion
// gate enforced.
func userPolicy(domain apix.DataDomain, maxBody int64, headers ...string) apix.Policy {
	return apix.Policy{
		Auth:     []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: maxBody, Surface: apix.SurfaceFirstPartyApp, DataDomain: domain, Headers: headers,
	}
}

// adminPolicy is a route for the shared admin key: a service principal with no tenant.
func adminPolicy(domain apix.DataDomain, maxBody int64) apix.Policy {
	return apix.Policy{
		Auth:     []apix.AuthClass{apix.AuthAdminKey},
		Deletion: apix.GateNone, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: maxBody, Surface: apix.SurfaceAdmin, DataDomain: domain,
	}
}

// publicPolicy is a route with no credentials and no tenant.
func publicPolicy(surface apix.Surface, domain apix.DataDomain) apix.Policy {
	return apix.Policy{
		Auth:     []apix.AuthClass{apix.AuthNone},
		Deletion: apix.GateNone, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: apix.BodyNone, Surface: surface, DataDomain: domain,
	}
}

func (u *unit) routes() []apix.Route {
	out := u.clientRoutes()
	out = append(out, u.userRoutes()...)
	return append(out, u.announcementRoutes()...)
}

// clientRoutes are routes 1 to 7 of the DESIGN note: client and fleet telemetry. Their
// rate limits are the contract's own (a document-store window and a Redis script with the
// contract's response), so the shell only records them.
func (u *unit) clientRoutes() []apix.Route {
	batches := userPolicy(apix.DomainMetrics, 2*128*kib)
	batches.RateLimit = apix.RateLimit{
		Name: "client_telemetry:batches", Subject: apix.SubjectCustom, Max: 10, Window: time.Minute,
		Outage: apix.OutageRefuse,
	}
	fleet := userPolicy(apix.DomainMetrics, 2*64*kib, "Content-Encoding", "X-App-Build", "X-App-Version")
	fleet.RateLimit = apix.RateLimit{
		Name: "telemetry:fleet", Subject: apix.SubjectCustom, Max: 12, Window: time.Hour, Outage: apix.OutageRefuse,
	}
	return []apix.Route{
		{
			Method: "POST", Pattern: "/v1/telemetry/client/batches", Policy: batches,
			Handle: apix.Typed(u.decodeBatch, u.acceptBatch, encodeJSON[batchReceipt]),
		},
		{
			Method: "POST", Pattern: "/v1/telemetry/home-rows", Policy: userPolicy(apix.DomainMetrics, smallBody),
			Handle: apix.Typed(u.decodeHomeRows, u.homeRows, encodeJSON[okBody]),
		},
		{
			Method: "GET", Pattern: "/v1/telemetry/client/aggregates",
			Policy: adminPolicy(apix.DomainMetrics, apix.BodyNone),
			Handle: apix.Typed(u.decodeAggregates, u.aggregates, encodeAggregates),
		},
		{
			Method: "POST", Pattern: "/v1/telemetry/client/ops/seal-day",
			Policy: adminPolicy(apix.DomainMetrics, smallBody),
			Handle: apix.Typed(u.decodeSeal, u.sealDay, encodeSeal),
		},
		{
			Method: "POST", Pattern: "/v1/telemetry/client/ops/purge-expired",
			Policy: adminPolicy(apix.DomainMetrics, apix.BodyNone),
			Handle: apix.Typed(decodeNothing, u.purgeExpired, encodeJSON[purgeBody]),
		},
		{
			Method: "POST", Pattern: "/v1/telemetry/client/ops/enroll-channel",
			Policy: adminPolicy(apix.DomainMetrics, smallBody),
			Handle: apix.Typed(u.decodeEnroll, u.enroll, encodeJSON[enrollBody]),
		},
		{
			Method: "POST", Pattern: "/v1/telemetry/fleet", Policy: fleet,
			Handle: apix.Typed(decodeFleet, u.fleetSummary, encodeJSON[fleetReceipt]),
		},
	}
}

// userRoutes are routes 8 to 12: feedback, CSAT and the unsubscribe link.
func (u *unit) userRoutes() []apix.Route {
	feedback := userPolicy(apix.DomainConversations, smallBody, "X-App-Platform", "X-App-Version", "X-App-Build")
	feedback.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	feedback.RateLimit = apix.RateLimit{
		Name: "memories:modify", Subject: apix.SubjectUID, Max: 120, Window: time.Hour, Outage: apix.OutageAllow,
	}
	// The writer's caller is named by the token, and an owner being deleted still gets the
	// confirmation page (DESIGN.md, T2), so the shell's gate does not run: the adapter's
	// fenced write is what refuses.
	writer := publicPolicy(apix.SurfaceSharedPublic, apix.DomainUserProfile)
	writer.Auth = []apix.AuthClass{apix.AuthSignedToken}
	return []apix.Route{
		{
			Method: "POST", Pattern: "/v1/mobile/feedback", Policy: feedback,
			Handle: apix.Typed(u.decodeFeedback, u.submitFeedback, encodeFeedback),
		},
		{
			Method: "GET", Pattern: "/v1/csat/config", Policy: userPolicy(apix.DomainUserProfile, apix.BodyNone),
			Handle: apix.Typed(decodeNothing, u.csatConfig, encodeCSATConfig),
		},
		{
			Method: "POST", Pattern: "/v1/csat/ratings", Policy: userPolicy(apix.DomainUserProfile, smallBody),
			Handle: apix.Typed(u.decodeCSATRating, u.rateCSAT, encodeCSATRating),
		},
		{
			Method: "GET", Pattern: "/email/unsubscribe",
			Policy: publicPolicy(apix.SurfaceSharedPublic, apix.DomainUserProfile),
			Handle: apix.Typed(u.decodeUnsubscribe, u.confirmUnsubscribe, confirmPage),
		},
		{
			Method: "POST", Pattern: "/email/unsubscribe", Policy: writer, Verify: u.verifyUnsubscribe,
			Handle: apix.Typed(decodeNothing, u.unsubscribe, htmlPage),
		},
	}
}

// announcementRoutes are routes 13 to 22. None has a route-policy manifest entry: this is
// where their policy is first stated, from the Python dependencies of each route.
func (u *unit) announcementRoutes() []apix.Route {
	const domain = apix.DomainUserProfile
	public := publicPolicy(apix.SurfaceFirstPartyApp, domain)
	const one = "/v1/announcements/{announcement_id}"
	return []apix.Route{
		{
			Method: "GET", Pattern: "/v1/announcements/changelogs", Policy: public,
			Handle: apix.Typed(decodeChangelogs, u.changelogs, announcementList),
		},
		{
			Method: "GET", Pattern: "/v1/announcements/features", Policy: public,
			Handle: apix.Typed(decodeFeatures, u.features, announcementList),
		},
		{
			Method: "GET", Pattern: "/v1/announcements/general", Policy: public,
			Handle: apix.Typed(decodeGeneral, u.general, announcementList),
		},
		{
			Method: "GET", Pattern: "/v1/announcements/pending", Policy: userPolicy(domain, apix.BodyNone),
			Handle: apix.Typed(decodePending, u.pending, announcementList),
		},
		{
			Method: "POST", Pattern: one + "/dismiss", Policy: userPolicy(domain, smallBody),
			Handle: apix.Typed(u.decodeDismiss, u.dismiss, encodeJSON[actionBody]),
		},
		{
			Method: "GET", Pattern: "/v1/announcements/all", Policy: adminPolicy(domain, apix.BodyNone),
			Handle: apix.Typed(decodeAdminList, u.adminList, announcementList),
		},
		{
			Method: "GET", Pattern: one, Policy: adminPolicy(domain, apix.BodyNone),
			Handle: apix.Typed(decodeID, u.adminGet, announcementOne),
		},
		{
			Method: "POST", Pattern: "/v1/announcements", Policy: adminPolicy(domain, documentBody),
			Handle: apix.Typed(u.decodeCreate, u.adminCreate, announcementOne),
		},
		{
			Method: "PUT", Pattern: one, Policy: adminPolicy(domain, documentBody),
			Handle: apix.Typed(decodeUpdate, u.adminUpdate, announcementOne),
		},
		{
			Method: "DELETE", Pattern: one, Policy: adminPolicy(domain, apix.BodyNone),
			Handle: apix.Typed(decodeDelete, u.adminDelete, encodeJSON[actionBody]),
		},
	}
}
