package apix

import "time"

// Policy is the Go form of one backend/route_policy_manifest.yaml entry, declared next to
// the route. Mount validates the required fields.
type Policy struct {
	// Effect declares handler side effects. Required by MountReadOnly.
	Effect Effect
	// AuthActivity independently opts authenticated admission into activity writes.
	AuthActivity AuthActivityMode
	// Auth lists the accepted mechanisms, tried in order.
	Auth []AuthClass
	// OptionalFirebaseAudience lets a public route lazily look up a UID through Call.AudienceUID.
	OptionalFirebaseAudience bool
	// Deletion says what the account-deletion gate does for this route.
	Deletion DeletionGate
	// BYOK selects the route's BYOK fence mode. The zero value validates credentials.
	BYOK BYOKMode
	// RateLimit names the shared counter this route spends from; NoRateLimit() when none.
	RateLimit RateLimit
	// Timeout is the deadline class; its duration comes from Config.Timeouts.
	Timeout TimeoutClass
	// MaxBodyBytes bounds the request body. BodyNone for a route that takes no body.
	MaxBodyBytes int64
	// StreamUpload authenticates before allowing the handler to consume multipart audio.
	StreamUpload bool
	// JSONBody checks JSON syntax before dependencies for FastAPI body models.
	JSONBody bool
	// StrictContentType limits JSONBody to declared JSON media, as in FastAPI 0.135.
	StrictContentType bool
	Surface           Surface
	DataDomain        DataDomain
	// Deprecated mirrors the manifest's deprecation state.
	Deprecated bool
	// Headers lists the request headers the handler may read through Input.Header.
	// Credential headers cannot be listed.
	Headers []string
}

// BodyNone is the MaxBodyBytes of a route that takes no request body. A body sent to such
// a route is not read.
const BodyNone int64 = -1

// BYOKMode is how a route handles bring-your-own-key validation.
type BYOKMode uint8

const (
	// BYOKValidate refuses invalid enrolled credentials.
	BYOKValidate BYOKMode = iota
	// BYOKRecovery keeps a recovery route reachable with invalid enrolled credentials.
	BYOKRecovery
)

// AuthClass is an authentication mechanism. The set is closed; zero is not a class.
type AuthClass string

// The two class names below are spelled as untyped constants first because gosec's
// hard-coded-credential rule (G101) reads a string literal assigned to a name containing
// "APIKey" or "Token" as a secret. They are names of mechanisms, not credentials.
const (
	developerKeyClass = "dev_api_key"
	signedLinkClass   = "signed_token"
)

// The authentication classes.
const (
	// AuthNone is a public route: no credentials, no tenant.
	AuthNone AuthClass = "none"
	// AuthFirebaseUser is a Firebase ID token (manifest: firebase_id_token).
	AuthFirebaseUser AuthClass = "firebase_user"
	// AuthAdminKeyUID is the "<ADMIN_KEY><uid>" bearer form, a user principal
	// (manifest: admin_key_uid_prefix).
	AuthAdminKeyUID AuthClass = "admin_key_uid"
	// AuthDevAPIKey is a Developer API key (manifest: developer_api_key).
	AuthDevAPIKey AuthClass = developerKeyClass
	// AuthMCPKey is an MCP API key (manifest: mcp_api_key).
	AuthMCPKey AuthClass = "mcp_key"
	// AuthMCPOAuth is an MCP OAuth access token (manifest: mcp_oauth).
	AuthMCPOAuth AuthClass = "mcp_oauth"
	// AuthAdminKey is the shared admin key in a header, a service principal
	// (manifest: admin_key).
	AuthAdminKey AuthClass = "admin_key"
	// AuthInternalOIDC is a Google-signed service identity token
	// (manifest: service_oidc, google_compute_identity_token).
	AuthInternalOIDC AuthClass = "internal_oidc"
	// AuthSupportCaller is the support API caller.
	AuthSupportCaller AuthClass = "support_caller"
	// AuthSignedToken is a per-route signed link or token, verified by Route.Verify
	// (manifest: webhook_signature, plugin_capability, beta_promotion_token,
	// codemagic_submission_token, desktop_preview_publish_key).
	AuthSignedToken AuthClass = signedLinkClass
)

// String is the class's name in logs and in refusals.
func (c AuthClass) String() string { return string(c) }

// AuthClasses returns every authentication class.
func AuthClasses() []AuthClass {
	return []AuthClass{
		AuthNone, AuthFirebaseUser, AuthAdminKeyUID, AuthDevAPIKey, AuthMCPKey, AuthMCPOAuth,
		AuthAdminKey, AuthInternalOIDC, AuthSupportCaller, AuthSignedToken,
	}
}

// Kind says whether a class authenticates a tenant, a service, or either.
func (c AuthClass) Kind() PrincipalKind {
	switch c {
	case AuthFirebaseUser, AuthAdminKeyUID, AuthDevAPIKey, AuthMCPKey, AuthMCPOAuth:
		return KindTenant
	case AuthNone, AuthAdminKey, AuthInternalOIDC:
		return KindService
	case AuthSupportCaller, AuthSignedToken:
		return KindEither
	}
	return ""
}

// PrincipalKind is whether a mechanism proves a tenant. The set is closed.
type PrincipalKind string

// The principal kinds.
const (
	// KindTenant classes always yield a tenant.
	KindTenant PrincipalKind = "tenant"
	// KindService classes never yield a tenant.
	KindService PrincipalKind = "service"
	// KindEither classes yield a tenant on some routes (a signed link names its owner).
	KindEither PrincipalKind = "either"
)

// DeletionGate is what the account-deletion gate does for a route. The set is closed.
type DeletionGate string

// The gate modes.
const (
	// GateEnforced refuses a request whose tenant has a blocking deletion marker.
	GateEnforced DeletionGate = "enforced"
	// GateOpen serves a deleting account. Only the account-deletion status, restore and
	// delete routes declare it; Mount refuses it outside DataDomain "auth".
	GateOpen DeletionGate = "open"
	// GateNone is for a route with no tenant.
	GateNone DeletionGate = "none"
)

// DeletionGates returns every gate mode.
func DeletionGates() []DeletionGate { return []DeletionGate{GateEnforced, GateOpen, GateNone} }

// RateLimit names the shared counter a route spends from and states its limit. Two routes
// that name one policy share one counter, so Mount refuses them when their numbers differ.
type RateLimit struct {
	// InHandler preserves the UID subject when the handler must charge the
	// limiter itself, after a dependency or with a route-specific refusal.
	InHandler bool
	// Name is the Python policy_name, the middle part of the Redis key rl:{name}:{key}.
	Name string
	// Subject says what the counter is keyed by.
	Subject RateSubject
	// Max is the base number of requests per Window, before the limiter's boost.
	Max int
	// Window is the counter's lifetime, in whole seconds.
	Window time.Duration
	// Outage says what happens when the limiter cannot be reached.
	Outage RateOutage
}

// NoRateLimit is the RateLimit of a route with no limit. It is explicit: the zero
// RateLimit does not mount.
func NoRateLimit() RateLimit {
	return RateLimit{Name: "none", Subject: SubjectNone, Outage: OutageNone}
}

// RateSubject is what a rate counter is keyed by. The set is closed and mirrors
// RATE_LIMIT_KEY_SUBJECTS in backend/scripts/route_policy_inventory.py.
type RateSubject string

// The rate subjects.
const (
	// SubjectUID keys by the principal's tenant.
	SubjectUID RateSubject = "uid"
	// SubjectAPIKey and SubjectAppKey key by Principal.RateKey.
	SubjectAPIKey RateSubject = "api_key"
	SubjectAppKey RateSubject = "app_key"
	// SubjectIP keys by the client address.
	SubjectIP RateSubject = "ip"
	// SubjectCustom is enforced by the unit through its own limiter port; the shell only
	// records the declaration.
	SubjectCustom RateSubject = "custom"
	// SubjectNone belongs to NoRateLimit.
	SubjectNone RateSubject = "none"
)

// RateSubjects returns every rate subject.
func RateSubjects() []RateSubject {
	return []RateSubject{SubjectUID, SubjectAPIKey, SubjectAppKey, SubjectIP, SubjectCustom, SubjectNone}
}

// RateOutage is what a limited route does when the limiter cannot be reached. The set is
// closed; the values are the manifest's enforcement names.
type RateOutage string

// The outage behaviours.
const (
	// OutageAllow serves the request (Python fail-open).
	OutageAllow RateOutage = "fail_open"
	// OutageRefuse answers 503 (Python fail_closed).
	OutageRefuse RateOutage = "fail_closed"
	// OutageNone belongs to NoRateLimit.
	OutageNone RateOutage = "none"
)

// RateOutages returns every outage behaviour.
func RateOutages() []RateOutage { return []RateOutage{OutageAllow, OutageRefuse, OutageNone} }

// TimeoutClass is a deadline class. The set is closed; the values are TIMEOUT_CLASSES in
// backend/scripts/route_policy_inventory.py, without "websocket" and "unknown".
type TimeoutClass string

// The timeout classes.
const (
	TimeoutDefault             TimeoutClass = "default_method"
	TimeoutSyncJob             TimeoutClass = "sync_job"
	TimeoutAudioMerge          TimeoutClass = "audio_merge"
	TimeoutAccountDeletionWipe TimeoutClass = "account_deletion_wipe"
	TimeoutListenFinalization  TimeoutClass = "listen_finalization"
	// TimeoutStream bounds the time to the first byte of a streamed response; the stream
	// itself is bounded by Config.StreamMax.
	TimeoutStream TimeoutClass = "streaming"
)

// TimeoutClasses returns every timeout class.
func TimeoutClasses() []TimeoutClass {
	return []TimeoutClass{
		TimeoutDefault, TimeoutSyncJob, TimeoutAudioMerge, TimeoutAccountDeletionWipe,
		TimeoutListenFinalization, TimeoutStream,
	}
}

// Surface is who a route is for. The set is closed; the values are SURFACES in
// backend/scripts/route_policy_inventory.py, without "unknown".
type Surface string

// The surfaces.
const (
	SurfaceFirstPartyApp        Surface = "first_party_app"
	SurfaceDeveloperAPI         Surface = "developer_api"
	SurfaceMCP                  Surface = "mcp"
	SurfaceOAuth                Surface = "oauth"
	SurfaceAdmin                Surface = "admin"
	SurfaceInternalTask         Surface = "internal_task"
	SurfaceInternalControlPlane Surface = "internal_control_plane"
	SurfaceDesktopUpdate        Surface = "desktop_update"
	SurfaceMonitoring           Surface = "monitoring"
	SurfaceSharedPublic         Surface = "shared_public"
	SurfaceWebhook              Surface = "webhook"
	SurfaceWellKnown            Surface = "well_known"
)

// Surfaces returns every surface.
func Surfaces() []Surface {
	return []Surface{
		SurfaceFirstPartyApp, SurfaceDeveloperAPI, SurfaceMCP, SurfaceOAuth, SurfaceAdmin,
		SurfaceInternalTask, SurfaceInternalControlPlane, SurfaceDesktopUpdate, SurfaceMonitoring,
		SurfaceSharedPublic, SurfaceWebhook, SurfaceWellKnown,
	}
}

// DataDomain is the kind of data a route touches. The set is closed; the values are
// DATA_DOMAINS in backend/scripts/route_policy_inventory.py, without "unknown".
type DataDomain string

// The data domains.
const (
	DomainConversations  DataDomain = "conversations"
	DomainMemories       DataDomain = "memories"
	DomainActionItems    DataDomain = "action_items"
	DomainUserProfile    DataDomain = "user_profile"
	DomainAuth           DataDomain = "auth"
	DomainBilling        DataDomain = "billing"
	DomainSyncAudio      DataDomain = "sync_audio"
	DomainChat           DataDomain = "chat"
	DomainApps           DataDomain = "apps"
	DomainCredentials    DataDomain = "credentials"
	DomainMetrics        DataDomain = "metrics"
	DomainFirmware       DataDomain = "firmware"
	DomainDesktopUpdates DataDomain = "desktop_updates"
)

// DataDomains returns every data domain.
func DataDomains() []DataDomain {
	return []DataDomain{
		DomainConversations, DomainMemories, DomainActionItems, DomainUserProfile, DomainAuth,
		DomainBilling, DomainSyncAudio, DomainChat, DomainApps, DomainCredentials, DomainMetrics,
		DomainFirmware, DomainDesktopUpdates,
	}
}
