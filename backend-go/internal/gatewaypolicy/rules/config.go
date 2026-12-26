package rules

import "time"

// ProviderRef names one provider and the model it is asked for.
type ProviderRef struct {
	Provider string
	Model    string
}

// Capabilities is what a lane, and every route that serves it, can do.
type Capabilities struct {
	TextInput        bool
	Streaming        bool
	StructuredOutput StructuredOutput
	Tools            bool
	Translation      bool
}

// CredentialPolicy is a lane's or route's credential contract.
type CredentialPolicy struct {
	Mode                       CredentialMode
	AllowBYOKToOmiPaidFallback bool
	FallbackEligible           []FailureClass
	NeverFallback              []FailureClass
}

// FallbackPolicy lists the failures a route may and may never fall back on.
type FallbackPolicy struct {
	FallbackOn      []FailureClass
	NeverFallbackOn []FailureClass
}

// Rollout is a route artifact's rollout stage and its share of traffic in percent.
type Rollout struct {
	Stage   RolloutStage
	Percent float64
}

// LaneTraits are the lane-specific behaviours that Python keys on lane-id literals. Here
// they are data on the lane, written by the configuration exporter.
type LaneTraits struct {
	// Dream marks the two Dream lanes: one provider call, reserved capacity, no fallback.
	Dream bool
	// ServiceTierFlex admits a caller's service_tier=flex.
	ServiceTierFlex bool
	// SingleAttempt caps the request at one provider attempt.
	SingleAttempt bool
	// FlexFirstDefault puts the lane in the default flex-first set.
	FlexFirstDefault bool
	// FlexFirstExcluded keeps the lane out of flex-first even when an operator names it.
	FlexFirstExcluded bool
	// FlexFirstTimeoutMs caps one flex-first attempt.
	FlexFirstTimeoutMs int
	// BackgroundFlexGate names the switch that admits the lane to background Flex.
	BackgroundFlexGate BackgroundFlexGate
	// BackgroundFlexReserveMs is kept back from the budget for the Standard attempt.
	BackgroundFlexReserveMs int
	// CacheSeed extends the cacheable prefix through the first user message.
	CacheSeed bool
	// OutlineCacheSwitch makes the lane's explicit caching depend on the outline switch.
	OutlineCacheSwitch bool
}

// Lane is one auto lane: the stable name callers send as the model.
type Lane struct {
	ID            string
	Surface       Surface
	Capabilities  Capabilities
	Credential    CredentialPolicy
	ActiveRoute   string
	LastKnownGood string
	Traits        LaneTraits
}

// Route is one route artifact: the providers that serve a lane and the rules for using them.
type Route struct {
	ID      string
	LaneID  string
	Surface Surface
	Primary ProviderRef
	// Fallbacks are tried in order after Primary, within the same route.
	Fallbacks []ProviderRef
	// ReservedCapacityOnly forbids pay-as-you-go capacity for the primary.
	ReservedCapacityOnly bool
	DreamMode            DreamMode
	Location             string
	// ProviderOptions are passed to the provider adapter as they are. No rule reads them.
	ProviderOptions map[string]any
	// OutputBudget is the route's default output cap in tokens; 0 means none.
	OutputBudget  int
	RequestMs     int
	MaxAttempts   int
	Capabilities  Capabilities
	Rollout       Rollout
	Credential    CredentialPolicy
	Fallback      FallbackPolicy
	ContentDigest string
}

// Refs is the route's providers in the order they may be tried.
func (r Route) Refs() []ProviderRef {
	return append([]ProviderRef{r.Primary}, r.Fallbacks...)
}

// CacheEntry maps a lane prefix to a cache mode. Order is significant: the first matching
// prefix wins.
type CacheEntry struct {
	Prefix string
	Mode   CacheMode
}

// CacheTable is one level of cache defaults: exact lanes, then prefixes in declared order.
type CacheTable struct {
	Lanes    map[string]CacheMode
	Prefixes []CacheEntry
}

// CachePolicies is the gateway's cache defaults: per provider first, then global.
type CachePolicies struct {
	Default   CacheMode
	Global    CacheTable
	Providers map[string]CacheTable
}

// Rate is an optional price in micro-USD per million units.
type Rate struct {
	MicroUSD int64
	Known    bool
}

// RateCard is the published price of one model from one provider, from a date onwards.
type RateCard struct {
	ID       string
	Provider string
	Model    string
	// EffectiveFrom is the first UTC day the card applies; the zero time means "from the start".
	EffectiveFrom time.Time

	Input        int64
	CachedInput  int64
	Output       int64
	CacheWrite   Rate
	CacheWrite1h Rate
	// CacheStorage is per million token-hours.
	CacheStorage Rate
	// AudioInput records the published audio input rate. No rule applies it: usage has no
	// split by modality.
	AudioInput Rate

	// LongContextThreshold is the total input context above which the long-context rates
	// apply to the whole request.
	LongContextThreshold   Rate
	LongContextInput       Rate
	LongContextCachedInput Rate
	LongContextOutput      Rate
	LongContextCacheWrite  Rate
	LongContextWrite1h     Rate
}

// ImageRateCard is the price of one generated image of a size and quality.
type ImageRateCard struct {
	ID               string
	Provider         string
	Model            string
	Size             string
	Quality          string
	MicroUSDPerImage int64
}

// PTActionKind is what the reserved-capacity policy decides for a managed Gemini request.
type PTActionKind string

// The actions of backend/config/vertex_reservations.py.
const (
	PTDedicated PTActionKind = "dedicated"
	PTShared    PTActionKind = "shared"
	PTRemap     PTActionKind = "remap"
	PTRefuse    PTActionKind = "refuse"
	PTLuna      PTActionKind = "luna"
)

// PTPolicy is the declared reserved-capacity (Vertex Provisioned Throughput) layout.
type PTPolicy struct {
	// CurrentModel holds the retiring order; TargetModel is where the order moves.
	CurrentModel string
	TargetModel  string
	LunaModel    string
	LunaFallback ProviderRef
	DreamModel   string
	// DreamLocation is the only location a Dream route may name.
	DreamLocation string
	// Anchors maps a desktop-requested model to its lane.
	Anchors map[string]string
	// ReservationModels are the models with a declared order.
	ReservationModels []string
	// PinModels are the models an operator pin may name and have it move both orders'
	// states. A pin outside ReservationModels is still refused when a request is planned.
	PinModels []string
	// DefaultInactiveLane is the product lane used when a request names none we know.
	DefaultInactiveLane string
	// InactiveDestinations says where each product lane goes once the old order is inactive.
	InactiveDestinations map[string]PTActionKind
}

// Config is the whole policy configuration. It is built once, validated, and never changed.
type Config struct {
	Lanes          map[string]Lane
	Routes         map[string]Route
	Cache          CachePolicies
	RateCards      []RateCard
	ImageRateCards []ImageRateCard
	PT             PTPolicy
}

// Switches are the operator switches, parsed once at start-up.
type Switches struct {
	// DreamOnDemand admits Dream's allowlisted on-demand capacity.
	DreamOnDemand bool
	// OutlineExplicitCache is the outline lane's explicit-cache switch (default on).
	OutlineExplicitCache bool
	// FlexFirstLanes replaces the default flex-first set when FlexFirstOverride is true.
	FlexFirstLanes    map[string]bool
	FlexFirstOverride bool
	// FlexFirstTimeoutMs replaces every lane's flex-first cap when positive.
	FlexFirstTimeoutMs int
	// BackgroundFlexRetry is the scoped background Flex switch (default on).
	BackgroundFlexRetry bool
	// BackgroundOutlineFlex admits the outline lane to background Flex.
	BackgroundOutlineFlex bool
	// BackgroundSummaryFlex admits the summary lane to background Flex.
	BackgroundSummaryFlex bool
	// PTPin is the operator's reservation-model pin; empty means none.
	PTPin string
	// PTOverrides forces a reservation's state; a model absent here follows observation.
	PTOverrides map[string]StateOverride
}

// DefaultSwitches are the values Python uses when no variable is set.
func DefaultSwitches() Switches {
	return Switches{OutlineExplicitCache: true, BackgroundFlexRetry: true}
}
