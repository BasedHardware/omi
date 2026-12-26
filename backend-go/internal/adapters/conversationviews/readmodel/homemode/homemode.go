// Package homemode negotiates which Home read serves GET /v1/conversations: Python's
// routers/conversations.py get_conversations read_page, before its page read. Resolve is
// pure; ReadFacts makes the per-owner reads Resolve needs, only on the branches where Python
// makes them, behind the same per-process caches Python keeps (caches.go).
//
// One ruled difference (SCA-9191, 2026-12-15): Go never certifies and creates a Home cutoff
// on first use. A missing stored cutoff answers legacy and reports CutoffMissing.
package homemode

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// The environment switches the negotiation reads, by their Python names. Only the two stages
// have a default that differs between unset and empty, so env reports presence.
const (
	EnvV3             = "CONVERSATIONS_V3"                             // "off" closes v3 for everyone
	EnvV3Stage        = "CONVERSATIONS_V3_STAGE"                       // "beta" when unset | "all" | other
	EnvV3Holdout      = "CONVERSATIONS_V3_HOLDOUT"                     // default on; a false word skips the holdout
	EnvV3Allowlist    = "CONVERSATIONS_V3_UID_ALLOWLIST"               // legacy members of conversations-v3
	EnvRolloutStage   = "OMI_ENV_STAGE"                                // prod | dev | local when unset | offline
	EnvIndexEnabled   = "OMI_HOME_VISIBILITY_INDEX_ENABLED"            // default on; kill switch
	EnvIndexOwners    = "OMI_HOME_VISIBILITY_INDEX_OWNERS"             // comma-separated owner ids
	EnvIndexPercent   = "OMI_HOME_VISIBILITY_INDEX_PERCENT"            // 0..100, default 0
	EnvIndexStage     = "OMI_HOME_VISIBILITY_INDEX_STAGE"              // "beta" admits beta-marker owners
	EnvIndexWriterSet = "OMI_HOME_VISIBILITY_INDEX_WRITERS_SERVING_AT" // the writer fence, ISO-8601 aware
)

// Header values for X-Omi-Home-Page-Mode, compared exactly as Python does.
const (
	modeAuto    = "auto"
	modeIndexed = "indexed"
	modeLegacy  = "legacy"
)

// CutoffOutcome is how the Home cutoff lookup ended: the label for the Go counter that
// mirrors Python's omi_home_index_cutoff_total. Empty means the lookup did not run.
type CutoffOutcome string

// The cutoff lookup outcomes. "missing" replaces Python's certify outcomes.
const (
	CutoffUnfenced CutoffOutcome = "unfenced" // no fence, a malformed one, or now before it: no read
	CutoffCached   CutoffOutcome = "cached"   // this process already read it
	CutoffStored   CutoffOutcome = "stored"   // read and raised to the fence
	CutoffMissing  CutoffOutcome = "missing"  // no usable stored cutoff: Python would certify and create one
	CutoffError    CutoffOutcome = "error"    // the read failed: legacy, as in Python
)

// Fault is a degraded read, for the integration to count by reason. Python logs or records
// each of these and carries on with the fallback; so does Go.
type Fault string

// The faults, in Python's terms.
const (
	FaultMarkerRead      Fault = "marker_read"      // a client-marker EXISTS failed: no marker
	FaultCohortRead      Fault = "cohort_read"      // reading rollout_cohorts/{uid} failed: membership unknown
	FaultCohortMalformed Fault = "cohort_malformed" // the document is not a cohorts map of boolean maps: unknown
	FaultHoldoutUnknown  Fault = "holdout_unknown"  // record_fallback v3_holdout -> admitted
)

// Facts are the per-owner answers read_page asks for. A fact Python would not have asked for
// on this request is left false or nil, and Resolve never consults it.
type Facts struct {
	V3         bool          // config.conversations_v3.conversations_v3_enabled
	HeldOut    bool          // config.conversations_v3.v3_intake_held_out
	Indexed    bool          // database.home_visibility_index.enabled
	Cutoff     *time.Time    // home_visibility_index.cutoff: the stored cutoff raised to the fence
	CutoffRead CutoffOutcome // empty when the cutoff was not looked up
	Faults     []Fault       // degraded reads this request made, in order
}

// Resolve is read_page's negotiation branch: which arm serves, and whether the offset and
// cursor restart at page one. A HomeCursorInvalid from the indexed read (legacy, restart)
// happens after this and belongs to the caller.
func Resolve(r readmodel.ListRequest, f Facts) readmodel.HomeMode {
	m := readmodel.HomeMode{DefaultHome: defaultHome(r), Arm: modeLegacy}
	m.V3Home = m.DefaultHome && f.V3 && !f.HeldOut
	m.ShowHeld = m.DefaultHome && !m.V3Home
	mode := header(r)
	m.Echo = mode == modeAuto || mode == modeLegacy || mode == modeIndexed
	if !m.V3Home || (mode != modeAuto && mode != modeIndexed) {
		return m
	}
	switch {
	case !probes(r, mode):
		// An auto continuation, or a cursorless indexed one, cannot say which candidate set
		// issued it: page one, legacy.
		m.Restart = true
	case f.Indexed && f.Cutoff != nil:
		m.Arm, m.Cutoff = modeIndexed, f.Cutoff
	case mode == modeIndexed:
		// Not admitted, or no cutoff: an indexed continuation restarts at page one.
		m.Restart = true
	}
	return m
}

// ReadFacts reads what Resolve needs for r, in Python's order and with its short circuits:
// nothing unless r is the default Home; the holdout only for a v3 owner; the index admission
// and cutoff only for a negotiated request that is not restarted. c is the process's caches
// (NewCaches); r.Now is their clock. tx is the request's one fenced read of r.Owner, the
// snapshot the page reads too (rollout_cohorts/{owner} and users/{owner}/home_list_index/cutoff,
// so the deletion marker is read once per request); rc is the Redis that holds Python's client
// markers. env is a lookup with presence, like os.LookupEnv. Every failure reads as Python's
// fallback and is listed in Facts.Faults, so there is no error.
func ReadFacts(ctx context.Context, tx docstore.TenantReadTx, exists Exists, c *Caches, r readmodel.ListRequest, env func(string) (string, bool)) Facts {
	return readFacts(r, env, c, reads{
		exists: func(key string) (bool, error) { return exists(ctx, key) },
		cohorts: func() (map[string]any, bool, error) {
			var fields map[string]any
			found, err := tx.RolloutCohorts(&fields)
			return fields, found, err
		},
		cutoff: func() (map[string]any, bool, error) {
			var fields map[string]any
			found, err := tx.Get([]string{"home_list_index", "cutoff"}, &fields)
			return fields, found, err
		},
	})
}

// AdmitsNew is triggers.admits_new's owner half: v3 is on for the owner and their new
// captures are not held out. The caller checks the source. cohorts reads
// rollout_cohorts/{owner}, and runs only when no cached membership answers.
func AdmitsNew(owned string, now time.Time, env func(string) (string, bool), c *Caches, exists func(key string) (bool, error), cohorts func() (map[string]any, bool, error)) (bool, []Fault) {
	var f Facts
	o := owner{id: owned, now: now, env: env, rd: reads{exists: exists, cohorts: cohorts}, c: c, f: &f}
	admitted := o.v3Enabled() && !o.heldOut()
	return admitted, f.Faults
}

// Exists is Redis EXISTS on one key: the only Redis call the Home negotiation makes, so a
// reader holding it cannot write Redis.
type Exists func(ctx context.Context, key string) (bool, error)

// RedisExists is Exists on rc, nil when rc is nil.
func RedisExists(rc *redisx.Client) Exists {
	if rc == nil {
		return nil
	}
	return func(ctx context.Context, key string) (bool, error) {
		v, err := rc.Do(ctx, "EXISTS", key)
		return err == nil && v.Int > 0, err
	}
}

// reads are ReadFacts' three stores, so the branch logic tests without servers.
type reads struct {
	exists  func(key string) (bool, error)       // Redis EXISTS
	cohorts func() (map[string]any, bool, error) // rollout_cohorts/{owner}
	cutoff  func() (map[string]any, bool, error) // users/{owner}/home_list_index/cutoff
}

func readFacts(r readmodel.ListRequest, env func(string) (string, bool), c *Caches, rd reads) Facts {
	var f Facts
	if !defaultHome(r) {
		return f
	}
	o := owner{id: r.Owner, now: r.Now, env: env, rd: rd, c: c, f: &f}
	f.V3 = o.v3Enabled()
	if !f.V3 {
		return f
	}
	f.HeldOut = o.heldOut()
	mode := header(r)
	if f.HeldOut || (mode != modeAuto && mode != modeIndexed) || !probes(r, mode) {
		return f
	}
	f.Indexed = o.indexEnabled()
	if f.Indexed {
		f.Cutoff, f.CutoffRead = o.cutoff()
	}
	return f
}

// defaultHome is read_page's default_home: no reveal filter and no date bound. reveal is
// include_discarded, a sent sources value (the raw string: "," reveals although it splits to
// nothing), folder_id (non-empty), starred, or statuses other than the default.
func defaultHome(r readmodel.ListRequest) bool {
	reveal := r.IncludeDiscarded || r.SourcesSent || (r.FolderID != nil && *r.FolderID != "") ||
		r.Starred != nil || strings.Join(r.Statuses, ",") != "processing,completed"
	return !reveal && r.Start == nil && r.End == nil
}

func header(r readmodel.ListRequest) string {
	if r.HomeModeHeader == nil {
		return ""
	}
	return *r.HomeModeHeader
}

// probes is false for the continuation Python restarts before any index lookup.
func probes(r readmodel.ListRequest, mode string) bool {
	continuation := r.Offset != 0 || r.Cursor != nil
	return !continuation || (mode != modeAuto && r.Cursor != nil)
}

// owner answers one owner's admission questions for one request.
type owner struct {
	id  string
	now time.Time
	env func(string) (string, bool)
	rd  reads
	c   *Caches
	f   *Facts

	seen, seenAsked bool
}

func (o *owner) get(key string) string {
	v, _ := o.env(key)
	return v
}

// getOr is os.getenv(key, fallback): the fallback only when the variable is unset.
func (o *owner) getOr(key, fallback string) string {
	if v, set := o.env(key); set {
		return v
	}
	return fallback
}

func (o *owner) fault(f Fault) { o.f.Faults = append(o.f.Faults, f) }

// v3Enabled is conversations_v3_enabled.
func (o *owner) v3Enabled() bool {
	if o.id == "" || lower(o.get(EnvV3)) == "off" {
		return false
	}
	stage := lower(o.getOr(EnvV3Stage, "beta"))
	if stage == "beta" && o.clientSeen() && o.capable() {
		return true
	}
	if stage == "all" && o.capable() {
		return true
	}
	member, _ := o.inCohort("conversations-v3", splitList(o.get(EnvV3Allowlist)))
	return member
}

// heldOut is v3_intake_held_out. Unknown membership admits (fails open) and is recorded.
func (o *owner) heldOut() bool {
	if !defaultOn(o.get(EnvV3Holdout)) {
		return false
	}
	member, known := o.inCohort("conversations-v3-holdout", nil)
	if !known {
		o.fault(FaultHoldoutUnknown)
	}
	return member
}

// indexEnabled is home_visibility_index.enabled.
func (o *owner) indexEnabled() bool {
	if o.id == "" || !killSwitchOn(o.get(EnvIndexEnabled)) {
		return false
	}
	if slices.Contains(splitList(o.get(EnvIndexOwners)), o.id) || bucket(o.id, "home-index-serve") < percent(o.get(EnvIndexPercent)) {
		return true
	}
	return lower(o.get(EnvIndexStage)) == "beta" && o.clientSeen()
}

// cutoff is home_visibility_index.cutoff without the first-use certify and create.
func (o *owner) cutoff() (*time.Time, CutoffOutcome) {
	fence, ok := writerFence(o.get(EnvIndexWriterSet))
	if !ok || o.now.Before(fence) {
		return nil, CutoffUnfenced
	}
	if stored, missing, hit := o.c.cutoff(o.id, o.now); hit {
		if missing {
			return nil, CutoffMissing
		}
		return raise(stored, fence), CutoffCached
	}
	fields, found, err := o.rd.cutoff()
	if err != nil {
		return nil, CutoffError // not cached, as in Python
	}
	stored, isTime := fields["cutoff"].(time.Time)
	if !found || !isTime {
		o.c.putCutoffMissing(o.id, o.now)
		return nil, CutoffMissing
	}
	o.c.putCutoff(o.id, stored)
	return raise(stored, fence), CutoffStored
}

// raise is max(stored, fence): a cutoff stored before the fence existed is raised to it.
func raise(stored, fence time.Time) *time.Time {
	if fence.After(stored) {
		stored = fence
	}
	return &stored
}

// clientSeen is beta_client_marker.client_seen_cached: the episodes client-seen marker.
func (o *owner) clientSeen() bool {
	if !o.seenAsked {
		o.seenAsked = true
		o.seen = o.marker(o.c.seen, "episodes:client_seen:")
	}
	return o.seen
}

// capable is client_capability.capable_cached. v3 admission asks it at most once.
func (o *owner) capable() bool {
	return o.marker(o.c.capable, "conversations_v3:client_capable:")
}

// marker reads one Redis marker through its cache. Both Python readers fail closed and cache
// the miss, so a fault is cached as absent too.
func (o *owner) marker(cache *ttlCache[bool], prefix string) bool {
	if o.id == "" {
		return false
	}
	if v, hit := cache.get(o.id, o.now); hit {
		return v
	}
	v, err := o.rd.exists(prefix + o.id)
	if err != nil {
		o.fault(FaultMarkerRead)
	}
	cache.put(o.id, v, o.now.Add(markerTTL))
	return v
}

// inCohort is in_rollout_cohort through utils/rollout_cohorts._in_rollout_cohort. known is
// false where Python raises RolloutCohortUnavailable for the holdout: membership unknown or
// OMI_ENV_STAGE invalid. Either way the answer is false.
func (o *owner) inCohort(name string, legacy []string) (member, known bool) {
	if !validUID(o.id) {
		return false, true
	}
	members, ok := o.membership()
	if !ok {
		return false, false
	}
	stage := lower(o.getOr(EnvRolloutStage, "local"))
	switch stage {
	case "prod", "dev", "local", "offline":
	default:
		return false, false
	}
	if value, listed := members[stage][name]; listed {
		return value, true
	}
	return slices.Contains(legacy, o.id), true
}

// membership is the cached database/rollout_cohorts.read_memberships: an absent document has
// no memberships; a failed read or a document that is not a cohorts map of boolean maps is
// unknown, and Python caches that for the TTL too.
func (o *owner) membership() (map[string]map[string]bool, bool) {
	if m, hit := o.c.members.get(o.id, o.now); hit {
		return m.flags, m.known
	}
	m := o.readMembership()
	o.c.members.put(o.id, m, o.now.Add(membershipTTL))
	return m.flags, m.known
}

func (o *owner) readMembership() membership {
	fields, found, err := o.rd.cohorts()
	if err != nil {
		o.fault(FaultCohortRead)
		return membership{}
	}
	if !found {
		return membership{flags: map[string]map[string]bool{}, known: true}
	}
	flags, ok := parseCohorts(fields["cohorts"])
	if !ok {
		o.fault(FaultCohortMalformed)
		return membership{}
	}
	return membership{flags: flags, known: true}
}

func parseCohorts(raw any) (map[string]map[string]bool, bool) {
	envs, ok := raw.(map[string]any)
	if !ok {
		return nil, false
	}
	out := make(map[string]map[string]bool, len(envs))
	for env, flags := range envs {
		inner, ok := flags.(map[string]any)
		if !ok {
			return nil, false
		}
		out[env] = make(map[string]bool, len(inner))
		for key, value := range inner {
			b, ok := value.(bool)
			if !ok {
				return nil, false
			}
			out[env][key] = b
		}
	}
	return out, true
}

// validUID is config.rollout_cohorts.valid_uid.
func validUID(uid string) bool {
	return uid != "" && strings.TrimSpace(uid) == uid && !strings.Contains(uid, "/") &&
		!strings.HasPrefix(uid, "_ramp") && len(uid) <= 256
}

// bucket is home_visibility_index._bucket: a stable 0-100 position of an owner per salt.
func bucket(uid, salt string) float64 {
	digest := sha256.Sum256([]byte(salt + ":" + uid))
	return float64(binary.BigEndian.Uint32(digest[:4])) / (1 << 32) * 100
}

// percent is home_visibility_index._percent: float(value or 0) clamped to 0..100, 0 when invalid.
func percent(raw string) float64 {
	value, ok := pyFloat(raw)
	if !ok || math.IsNaN(value) {
		return 0
	}
	return min(100, max(0, value))
}

// pyFloat parses as Python's float(): surrounding space, digit-grouping underscores, no hex.
// An empty value is Python's `or 0`.
func pyFloat(raw string) (float64, bool) {
	s := strings.TrimSpace(raw)
	if raw == "" {
		return 0, true
	}
	if strings.ContainsAny(s, "xX") {
		return 0, false
	}
	if strings.Contains(s, "_") {
		for i := range len(s) {
			if s[i] == '_' && (i == 0 || i == len(s)-1 || !isDigit(s[i-1]) || !isDigit(s[i+1])) {
				return 0, false
			}
		}
		s = strings.ReplaceAll(s, "_", "")
	}
	value, err := strconv.ParseFloat(s, 64)
	return value, err == nil
}

func isDigit(c byte) bool { return '0' <= c && c <= '9' }

// defaultOn is config.refactor_modes.default_on: on unless a false word.
func defaultOn(raw string) bool {
	switch lower(raw) {
	case "0", "false", "off", "no":
		return false
	default:
		return true
	}
}

// killSwitchOn is home_visibility_index.index_enabled: the same false words, default true.
func killSwitchOn(raw string) bool {
	if raw == "" {
		return true
	}
	return defaultOn(raw)
}

func lower(raw string) string { return strings.ToLower(strings.TrimSpace(raw)) }

func splitList(raw string) []string {
	var out []string
	for item := range strings.SplitSeq(raw, ",") {
		if item = strings.TrimSpace(item); item != "" {
			out = append(out, item)
		}
	}
	return out
}
