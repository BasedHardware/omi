// Package homemode negotiates which Home read serves GET /v1/conversations: Python's
// routers/conversations.py get_conversations read_page, before its page read. Resolve is
// pure; ReadFacts makes the per-owner reads Resolve needs, and only on the branches where
// Python makes them.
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

// The environment switches the negotiation reads, by their Python names.
const (
	EnvV3             = "CONVERSATIONS_V3"                             // "off" closes v3 for everyone
	EnvV3Stage        = "CONVERSATIONS_V3_STAGE"                       // "beta" (default) | "all" | other
	EnvV3Holdout      = "CONVERSATIONS_V3_HOLDOUT"                     // default on; a false word skips the holdout
	EnvV3Allowlist    = "CONVERSATIONS_V3_UID_ALLOWLIST"               // legacy members of conversations-v3
	EnvRolloutStage   = "OMI_ENV_STAGE"                                // prod | dev | local (default) | offline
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

// The cutoff lookup outcomes. Python's "cached" is "stored" here (Go reads each request), and
// "missing" replaces Python's certify outcomes.
const (
	CutoffUnfenced CutoffOutcome = "unfenced" // no fence, a malformed one, or now before it: no read
	CutoffStored   CutoffOutcome = "stored"   // read and raised to the fence
	CutoffMissing  CutoffOutcome = "missing"  // no usable stored cutoff: Python would certify and create one
	CutoffError    CutoffOutcome = "error"    // the read failed: legacy, as in Python
)

// Facts are the per-owner answers read_page asks for. A fact Python would not have asked for
// on this request is left false or nil, and Resolve never consults it.
type Facts struct {
	V3         bool          // config.conversations_v3.conversations_v3_enabled
	HeldOut    bool          // config.conversations_v3.v3_intake_held_out
	Indexed    bool          // database.home_visibility_index.enabled
	Cutoff     *time.Time    // home_visibility_index.cutoff: the stored cutoff raised to the fence
	CutoffRead CutoffOutcome // empty when the cutoff was not looked up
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
// and cutoff only for a negotiated request that is not restarted. tx is a fenced read of
// r.Owner (it reads rollout_cohorts/{owner} and users/{owner}/home_list_index/cutoff); rc is
// the Redis that holds Python's client markers. Every failure reads as Python's fallback, so
// there is no error: membership and marker faults admit nothing, a cutoff fault is legacy.
func ReadFacts(ctx context.Context, tx *docstore.Tx, rc *redisx.Client, r readmodel.ListRequest, env func(string) string) Facts {
	owner := r.Owner
	return readFacts(r, env, reads{
		exists: func(key string) bool {
			v, err := rc.Do(ctx, "EXISTS", key)
			return err == nil && v.Int > 0
		},
		cohorts: func() (map[string]any, bool, error) {
			return getDoc(tx, "rollout_cohorts", owner)
		},
		cutoff: func() (map[string]any, bool, error) {
			return getDoc(tx, "users", owner, "home_list_index", "cutoff")
		},
	})
}

func getDoc(tx *docstore.Tx, collection, id string, more ...string) (map[string]any, bool, error) {
	ref, err := docstore.Doc(collection, id, more...)
	if err != nil {
		return nil, false, err
	}
	var fields map[string]any
	found, err := tx.Get(ref, &fields)
	return fields, found, err
}

// reads are ReadFacts' three stores, so the branch logic tests without servers.
type reads struct {
	exists  func(key string) bool                // Redis EXISTS; a fault reads as absent
	cohorts func() (map[string]any, bool, error) // rollout_cohorts/{owner}
	cutoff  func() (map[string]any, bool, error) // users/{owner}/home_list_index/cutoff
}

func readFacts(r readmodel.ListRequest, env func(string) string, rd reads) Facts {
	var f Facts
	if !defaultHome(r) {
		return f
	}
	o := owner{id: r.Owner, env: env, rd: rd}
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
		f.Cutoff, f.CutoffRead = o.cutoff(r.Now)
	}
	return f
}

// defaultHome is read_page's default_home: no reveal filter and no date bound. reveal is
// include_discarded, sources, folder_id (non-empty), starred, or statuses other than the default.
func defaultHome(r readmodel.ListRequest) bool {
	reveal := r.IncludeDiscarded || len(r.Sources) > 0 || (r.FolderID != nil && *r.FolderID != "") ||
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

// owner answers one owner's admission questions, reading each store at most once.
type owner struct {
	id  string
	env func(string) string
	rd  reads

	seen, seenRead       bool
	cohorts, cohortsRead bool
	members              map[string]map[string]bool
}

// v3Enabled is conversations_v3_enabled.
func (o *owner) v3Enabled() bool {
	if o.id == "" || lower(o.env(EnvV3)) == "off" {
		return false
	}
	stage := lower(o.env(EnvV3Stage))
	if stage == "" {
		stage = "beta" // the env func cannot tell unset from empty; Python defaults only unset
	}
	if stage == "beta" && o.clientSeen() && o.capable() {
		return true
	}
	if stage == "all" && o.capable() {
		return true
	}
	return o.inCohort("conversations-v3", splitList(o.env(EnvV3Allowlist)))
}

// heldOut is v3_intake_held_out. Unknown membership admits (fails open), so it reads false.
func (o *owner) heldOut() bool {
	if !defaultOn(o.env(EnvV3Holdout)) {
		return false
	}
	return o.inCohort("conversations-v3-holdout", nil)
}

// indexEnabled is home_visibility_index.enabled.
func (o *owner) indexEnabled() bool {
	if o.id == "" || !killSwitchOn(o.env(EnvIndexEnabled)) {
		return false
	}
	if slices.Contains(splitList(o.env(EnvIndexOwners)), o.id) || bucket(o.id, "home-index-serve") < percent(o.env(EnvIndexPercent)) {
		return true
	}
	return lower(o.env(EnvIndexStage)) == "beta" && o.clientSeen()
}

// cutoff is home_visibility_index.cutoff without the first-use certify and create.
func (o *owner) cutoff(now time.Time) (*time.Time, CutoffOutcome) {
	fence, ok := writerFence(o.env(EnvIndexWriterSet))
	if !ok || now.Before(fence) {
		return nil, CutoffUnfenced
	}
	fields, found, err := o.rd.cutoff()
	if err != nil {
		return nil, CutoffError
	}
	stored, isTime := fields["cutoff"].(time.Time)
	if !found || !isTime {
		return nil, CutoffMissing
	}
	value := stored
	if fence.After(value) {
		value = fence
	}
	return &value, CutoffStored
}

// clientSeen is beta_client_marker.client_seen_cached: the episodes client-seen marker.
func (o *owner) clientSeen() bool {
	if !o.seenRead {
		o.seenRead, o.seen = true, o.id != "" && o.rd.exists("episodes:client_seen:"+o.id)
	}
	return o.seen
}

// capable is client_capability.capable_cached. Read at most once per request, as Python's
// v3 admission asks it at most once.
func (o *owner) capable() bool {
	return o.id != "" && o.rd.exists("conversations_v3:client_capable:"+o.id)
}

// inCohort is in_rollout_cohort through utils/rollout_cohorts._in_rollout_cohort. Unknown
// membership (a read fault, a malformed document, an invalid OMI_ENV_STAGE) is a miss for
// conversations-v3 and an admitting fallback for the holdout: false either way.
func (o *owner) inCohort(name string, legacy []string) bool {
	if !validUID(o.id) {
		return false
	}
	members, ok := o.membership()
	if !ok {
		return false
	}
	stage := o.env(EnvRolloutStage)
	if stage == "" {
		stage = "local"
	}
	switch lower(stage) {
	case "prod", "dev", "local", "offline":
	default:
		return false
	}
	if value, listed := members[lower(stage)][name]; listed {
		return value
	}
	return slices.Contains(legacy, o.id)
}

// membership is database/rollout_cohorts._read_memberships: an absent document has no
// memberships; a document without a cohorts map of boolean maps is unknown membership.
func (o *owner) membership() (map[string]map[string]bool, bool) {
	if o.cohortsRead {
		return o.members, o.cohorts
	}
	o.cohortsRead = true
	fields, found, err := o.rd.cohorts()
	if err != nil {
		return nil, false
	}
	o.cohorts, o.members = true, map[string]map[string]bool{}
	if !found {
		return o.members, true
	}
	raw, isMap := fields["cohorts"].(map[string]any)
	if !isMap {
		o.cohorts = false
		return nil, false
	}
	for env, flags := range raw {
		inner, isFlags := flags.(map[string]any)
		if !isFlags {
			o.cohorts = false
			return nil, false
		}
		o.members[env] = map[string]bool{}
		for key, value := range inner {
			b, isBool := value.(bool)
			if !isBool {
				o.cohorts = false
				return nil, false
			}
			o.members[env][key] = b
		}
	}
	return o.members, true
}

// validUID is config.rollout_cohorts.valid_uid.
func validUID(uid string) bool {
	return uid != "" && strings.TrimSpace(uid) == uid && !strings.Contains(uid, "/") &&
		!strings.HasPrefix(uid, "_ramp") && len(uid) <= 256
}

// writerFence is home_visibility_index.writer_fence: an aware ISO-8601 time, else none.
func writerFence(raw string) (time.Time, bool) {
	raw = strings.ReplaceAll(strings.TrimSpace(raw), "Z", "+00:00")
	if raw == "" {
		return time.Time{}, false
	}
	for _, layout := range []string{
		"2006-01-02T15:04:05.999999999-07:00", "2006-01-02 15:04:05.999999999-07:00",
		"2006-01-02T15:04-07:00", "2006-01-02 15:04-07:00",
	} {
		if t, err := time.Parse(layout, raw); err == nil {
			return t, true
		}
	}
	return time.Time{}, false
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
