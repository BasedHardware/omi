package rules

import (
	"math"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

const (
	// CoalesceLegacyWindow is the default producer hold.
	CoalesceLegacyWindow = time.Minute
	// CoalesceLease is the lifetime of a sealed group's drain claim.
	CoalesceLease = 2 * time.Minute

	maxMemberBytes = 2 * 1024 * 1024
	maxGroupBytes  = 8 * 1024 * 1024
	maxGroupFiles  = 20
)

// CoalescingEnabled parses BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED.
// backend/config/batch_pipeline_coalescing.py:34-35.
func CoalescingEnabled(raw string) bool {
	return strings.EqualFold(strings.TrimSpace(raw), "true")
}

// CoalescingWindow selects the positively free owner's window. An empty,
// malformed, nonfinite or short override leaves the original 60-second hold.
// backend/config/batch_pipeline_coalescing.py:8,22-31;
// backend/utils/batch_pipeline/upload_coalescing.py:189-192.
func CoalescingWindow(entitlement string, lane Lane, priority Priority, free, backlog string) time.Duration {
	if entitlement != "free" {
		return CoalesceLegacyWindow
	}
	raw := free
	if lane == BackfillLane || priority != Fresh {
		raw = backlog
	}
	raw = strings.TrimSpace(raw)
	seconds, err := strconv.ParseFloat(raw, 64)
	if err != nil || strings.ContainsAny(raw, "xX") || math.IsNaN(seconds) || math.IsInf(seconds, 0) || seconds < 60 {
		return CoalesceLegacyWindow
	}
	return time.Duration(min(900, seconds) * float64(time.Second))
}

// CoalescingHoldBudget is the separate deadline-aware legacy hold helper.
// Only internal batch pre-unit calls without either budget input get the 60s default.
// backend/config/batch_pipeline_coalescing.py:38-54.
func CoalescingHoldBudget(now float64, deadline, reserve *float64, batchPreUnit bool) float64 {
	if batchPreUnit && deadline == nil && reserve == nil {
		return 60
	}
	if deadline == nil || reserve == nil || *reserve < 0 ||
		!finiteCoalescingNumber(now) || !finiteCoalescingNumber(*deadline) || !finiteCoalescingNumber(*reserve) {
		return 0
	}
	return max(0, min(60, *deadline-*reserve-now))
}

// CoalesceEligibility carries route, capture and request facts from the trusted edge.
type CoalesceEligibility struct {
	Drain, Existing, Adoption, Provider, Sampled, RecordOrigin, AlternateDecoder bool
	Repair, Release, UsagePeriod, CoverageMode, UntrustedCapture, ManualEnd      bool
	OwnKey, CaptureEvidence, EarlyReceivedClock                                  bool
	Target, Device, Session, Language, InputLanguage                             string
	SupportedLanguage                                                            bool
}

// EligibleForCoalescing runs before the ordinary decode path.
// backend/utils/batch_pipeline/intake.py:1070-1096,1540-1548,1591-1621;
// backend/utils/batch_pipeline/upload_coalescing.py:162-181.
func EligibleForCoalescing(enabled bool, f CoalesceEligibility) bool {
	return enabled && !f.Drain && !f.Existing && !f.Adoption && !f.Provider && !f.Sampled &&
		!f.RecordOrigin && !f.AlternateDecoder && !f.Repair && !f.Release && !f.UsagePeriod &&
		!f.CoverageMode && !f.UntrustedCapture && !f.ManualEnd && !f.OwnKey && !f.CaptureEvidence &&
		!f.EarlyReceivedClock && f.Target != "" && f.Device != "" && f.Session != "" &&
		utf8.RuneCountInString(f.Session) <= 128 && f.SupportedLanguage &&
		f.Language != "" && f.Language != "multi" && f.Language == f.InputLanguage
}

// CoalescePacking is measured by inspecting copies of the original sync files.
// Filename digests are from the original basenames, with exact duplicates preserved
// for validation. SourceFrames excludes silence inserted by grouped decoding.
type CoalescePacking struct {
	ArgumentBytes, RawBytes, EncodedBytes int
	FilenameDigests                       []string
	Start, End, Seconds                   float64
	OriginalUnits                         int
	SourceFrames                          int64
}

// Valid reports whether the member fits the pre-unit custody protocol. The raw
// packer validates .bin basenames and supplies the exact Python JSON byte sizes.
// backend/utils/batch_pipeline/upload_coalescing.py:101-159.
func (p CoalescePacking) Valid() bool {
	return p.ArgumentBytes >= 0 && p.ArgumentBytes <= 64*1024 &&
		p.RawBytes >= 0 && p.RawBytes <= maxMemberBytes && p.EncodedBytes > 0 &&
		len(p.FilenameDigests) > 0 && len(p.FilenameDigests) <= maxGroupFiles &&
		validCoalesceFilenames(p.FilenameDigests) && p.OriginalUnits > 0 &&
		finiteCoalescingNumber(p.Start) && finiteCoalescingNumber(p.End) &&
		p.End >= p.Start && p.Seconds >= 0 && p.Seconds <= 300
}

func validCoalesceFilenames(names []string) bool {
	seen := make(map[string]bool, len(names))
	for _, name := range names {
		if name == "" || seen[name] {
			return false
		}
		seen[name] = true
	}
	return true
}

func finiteCoalescingNumber(n float64) bool { return !math.IsInf(n, 0) && !math.IsNaN(n) }

// CoalesceState describes a group's custody phase.
type CoalesceState string

// Group phases in backend/database/batch_pipeline_coalescing.py:41-43,91-103,153,240.
const (
	CoalesceHolding CoalesceState = "holding"
	CoalesceSealed  CoalesceState = "sealed"
	CoalesceDone    CoalesceState = "done"
)

// CoalesceMode is the frozen drain path, including the producer-off conversion.
type CoalesceMode string

// Drain modes in backend/database/batch_pipeline_coalescing.py:155-159.
const (
	CoalesceMerged     CoalesceMode = "merged"
	CoalesceIndividual CoalesceMode = "individual"
)

// CoalesceProfile describes the reader protocol needed by a group.
type CoalesceProfile string

// Profiles in backend/database/batch_pipeline_coalescing.py:56-61.
const (
	CoalesceLegacy   CoalesceProfile = "legacy"
	CoalesceExtended CoalesceProfile = "extended_v2"
)

// CoalesceSpan is the portion of a stored member used by the join decision.
type CoalesceSpan struct {
	Start, End      float64
	FilenameDigests []string
}

// CoalesceGroupFacts describes the head for this exact compatibility key.
type CoalesceGroupFacts struct {
	State                 CoalesceState
	Profile               CoalesceProfile
	Window                time.Duration
	ReleaseBy, LeaseUntil time.Time
	Mode                  CoalesceMode
	Bytes, Files          int
	Seconds               float64
	Members               []CoalesceSpan
}

// CoalesceOfferFacts are read together before deciding ownership.
type CoalesceOfferFacts struct {
	Now, LastHealthyScan      time.Time
	ExistingJob               string
	GlobalGroups, OwnerGroups int
	Group                     *CoalesceGroupFacts
	ExtendedReadersReady      bool
}

// CoalesceAction tells the store which atomic change to perform.
type CoalesceAction string

// Hold dispositions in backend/database/batch_pipeline_coalescing.py:33-82,87-130.
const (
	CoalesceBypass   CoalesceAction = "bypass"
	CoalesceExisting CoalesceAction = "existing"
	CoalesceWait     CoalesceAction = "wait"
	CoalesceRelease  CoalesceAction = "release_then_wait"
	CoalesceCreate   CoalesceAction = "create"
	CoalesceJoin     CoalesceAction = "join"
)

// CoalesceDecision describes a hold, bypass, replay or retry with client custody.
type CoalesceDecision struct {
	Action    CoalesceAction
	JobID     string
	Profile   CoalesceProfile
	Window    time.Duration
	ReleaseBy time.Time
}

// DecideCoalescing applies quota, ordering, profile and member limits using the
// locked head for the candidate's compatibility key.
// backend/database/batch_pipeline_coalescing.py:30-112;
// backend/config/batch_pipeline_coalescing.py:8-19;
// backend/database/batch_coalescing_capabilities.py:48-68.
func DecideCoalescing(f CoalesceOfferFacts, p CoalescePacking, entitlement string, window time.Duration) CoalesceDecision {
	if f.ExistingJob != "" {
		return CoalesceDecision{Action: CoalesceExisting, JobID: f.ExistingJob}
	}
	group := f.Group
	joining := group != nil && group.State == CoalesceHolding && group.ReleaseBy.After(f.Now)
	if group != nil && !joining && group.State != CoalesceDone {
		return CoalesceDecision{Action: CoalesceWait}
	}
	if age := f.Now.Sub(f.LastHealthyScan); f.LastHealthyScan.IsZero() || age < -5*time.Second || age > 5*time.Second {
		return declineCoalescing(joining, f.Now)
	}
	if !joining && (f.GlobalGroups >= 64 || f.OwnerGroups >= 2) {
		return CoalesceDecision{Action: CoalesceBypass}
	}
	profile := CoalesceLegacy
	if window > CoalesceLegacyWindow && entitlement == "free" && p.End-p.Start <= 600 && f.ExtendedReadersReady {
		profile = CoalesceExtended
	} else {
		window = CoalesceLegacyWindow
	}
	if !joining {
		return CoalesceDecision{Action: CoalesceCreate, Profile: profile, Window: window, ReleaseBy: f.Now.Add(window)}
	}
	if !canJoinCoalescing(*group, p, profile, window) {
		return declineCoalescing(true, f.Now)
	}
	return CoalesceDecision{Action: CoalesceJoin, Profile: profile, Window: window, ReleaseBy: group.ReleaseBy}
}

func declineCoalescing(joining bool, now time.Time) CoalesceDecision {
	if joining {
		return CoalesceDecision{Action: CoalesceRelease, ReleaseBy: now}
	}
	return CoalesceDecision{Action: CoalesceBypass}
}

func canJoinCoalescing(g CoalesceGroupFacts, p CoalescePacking, profile CoalesceProfile, window time.Duration) bool {
	if g.Profile == "" {
		g.Profile = CoalesceLegacy
	}
	if g.Window == 0 {
		g.Window = CoalesceLegacyWindow
	}
	memberLimit, audioLimit := 4, 300.0
	if profile == CoalesceExtended {
		memberLimit, audioLimit = 16, 600
	}
	if g.Profile != profile || g.Window != window || len(g.Members) >= memberLimit ||
		g.Bytes+p.EncodedBytes > maxGroupBytes || g.Files+len(p.FilenameDigests) > maxGroupFiles ||
		g.Seconds+p.Seconds > audioLimit {
		return false
	}
	first, last := p.Start, p.End
	for _, member := range g.Members {
		if !(p.End <= member.Start || p.Start >= member.End) || slices.ContainsFunc(member.FilenameDigests, func(name string) bool {
			return slices.Contains(p.FilenameDigests, name)
		}) {
			return false
		}
		first, last = min(first, member.Start), max(last, member.End)
	}
	return profile != CoalesceExtended || last-first <= audioLimit
}

// CoalesceSeal returns the drain mode and whether this group may be claimed now.
// The store sorts and freezes members and records a fresh token and lease on success.
// backend/database/batch_pipeline_coalescing.py:137-160.
func CoalesceSeal(g CoalesceGroupFacts, now time.Time, producerEnabled, mergedAdmissionExists bool) (CoalesceMode, bool) {
	if g.State == CoalesceDone || g.LeaseUntil.After(now) ||
		(g.State == CoalesceHolding && producerEnabled && g.ReleaseBy.After(now)) {
		return "", false
	}
	if g.Mode == CoalesceIndividual || (!producerEnabled && !mergedAdmissionExists) {
		return CoalesceIndividual, true
	}
	return CoalesceMerged, true
}
