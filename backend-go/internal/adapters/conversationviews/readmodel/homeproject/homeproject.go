// Package homeproject is the Home presentation of a prepared conversation row (SCA-9191, C10).
//
// ListRow is the list route's per-row finish step in Python's order: home_step.project,
// transcribing_hold.project (home_list=True), historical_projection.project,
// render.redact_conversation_for_list, then the router's locked-row
// home_list_transcript_evidence pop. DetailHold is the detail route's
// transcribing_hold.project and historical_projection.project. Both are pure: they read
// only the row, the admission, the clock value and the environment map they are given,
// and never change the row they receive.
//
// Python's datetimes carry microseconds, so every time this package compares is truncated
// to the microsecond first.
package homeproject

import (
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	recording "github.com/BasedHardware/omi/backend-go/internal/recording/rules"
)

// Home steps (utils/conversations/home_step.py).
const (
	stepReady        = "ready"
	stepTranscribing = "transcribing"
	stepWritingNotes = "writing_notes"
	stepFailed       = "failed"
	stepNoise        = "noise"
)

const (
	serverMinimum       = "server_minimum"
	statusCompleted     = "completed"
	statusProcessing    = "processing"
	keyStructured       = "structured"
	keyStatus           = "status"
	keyTitle            = "title"
	keyHomeStep         = "home_step"
	keySummaryRetryable = "summary_retryable"
	keyTranscripts      = "transcript_segments"
	homePrefix          = "home_transcription"
	episodePrefix       = "episode_transcription"
	noSummaryTitle      = "No summary"
	transcribingTitle   = "Transcribing…"
	failedTitle         = "Couldn't transcribe"
	recordingLabel      = "Recording"
	// LEGACY_TRANSCRIPTION_SECONDS and SETTLING_MAX_HOLD_SECONDS.
	legacyTranscriptionSeconds = 2 * 60 * 60
	settlingMaxHoldSeconds     = 2 * 60 * 60
	// The largest POSIX second datetime.fromtimestamp accepts (9999-12-31T23:59:59Z).
	maxPythonTimestamp = 253402300799
)

// ConfigKeys are the environment variables ListRow and DetailHold read from HomeConfig.
// The integration reads each once per process; an unset variable is absent from the map,
// because Python treats unset and empty differently.
func ConfigKeys() []string {
	return []string{
		"GO_RECORDING_STATE_READS",
		"HOME_STEP_PROJECTION",
		"HOME_EMPTY_OUTPUT_NOISE",
		"HOME_PROCESSING_MAX_AGE_SECONDS",
		"HOME_SETTLED_EMPTY_WIRE_ENABLED",
		"HOME_TRANSCRIPTION_PRESENTATION_GATE",
		"HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED",
		"HOME_TRANSCRIPTION_MAX_AGE_SECONDS",
		"HOME_TRANSCRIPTION_DEADLINE_SECONDS",
		"HOME_TRANSCRIPTION_SEAL_WAIT_ENABLED",
		"CONVERSATION_PENDING_TRANSCRIPTION_RETRY_ENABLED",
		"HOME_STALE_EMPTY_CAPTURE_NOISE_ENABLED",
		"HISTORICAL_SUMMARY_ON_OPEN_ENABLED",
		"ENRICHMENT_MAX_AGE_HOURS",
		"FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED",
		"CAPTURE_COVERAGE_MODE",
	}
}

// RaiseError means Python raises on this row, so its request answers 500. Go does not serve
// the row: the integration answers Python's status and counts Reason.
type RaiseError struct {
	// Reason names the raise: structured_not_dict, locked_structured_not_dict,
	// unhashable_<field>, <field>_not_iterable or datetime_overflow.
	Reason string
}

func (e *RaiseError) Error() string { return "homeproject: python raises on this row: " + e.Reason }

// ListRow is one served list row: routers/conversations.py finish_page, without the heal.
// It returns a *RaiseError where Python raises.
func ListRow(r readmodel.Row, in readmodel.ListRowInputs) (readmodel.Served, error) {
	p := newProjector(in.Config, in.Now)
	row := cloneMap(r)
	p.homeStep(row, in.ShowHeld)
	p.holdProject(row, true, in.Admission)
	p.historical(row)
	p.redactForList(row)
	if p.err != nil {
		return nil, p.err
	}
	if truthy(row["is_locked"]) {
		delete(row, "home_list_transcript_evidence")
	}
	return readmodel.Served(row), nil
}

// homeStep is home_step.project.
func (p *projector) homeStep(row map[string]any, showHeld bool) {
	if p.projectRecording(row) {
		return
	}
	step := p.classify(row, showHeld)
	if step == stepReady {
		// home_latency.observe tests record_lane_owner against a set.
		p.inSet(row["record_lane_owner"], "record_lane_owner", "batch_live_v1", "batch_sync_v1")
	}
	if step != "" {
		row[keyHomeStep] = step
	}
	p.emptyCaptureProject(row)
	p.legacyEmptyWire(row, step == stepNoise)
}

// CardHold applies transcribing_hold.project to a caller-owned card and its
// structured map. Cards do not run detail history or load job admissions.
func CardHold(row readmodel.Row, now time.Time, cfg readmodel.HomeConfig) error {
	// Cards only share the recording switch with the list and detail projections.
	p := newProjector(nil, now)
	p.cfg.recordingReads = defaultOn(cfg, "GO_RECORDING_STATE_READS")
	p.holdProject(row, false, nil)
	if p.err != nil {
		return p.err
	}
	return nil
}

// DetailHold is the detail route's transcribing hold and historical projection. It returns
// a *RaiseError where Python raises.
func DetailHold(
	r readmodel.Row, a *readmodel.Admission, now time.Time, cfg readmodel.HomeConfig,
) (readmodel.Row, error) {
	p := newProjector(cfg, now)
	row := cloneMap(r)
	p.holdProject(row, false, a)
	p.historical(row)
	if p.err != nil {
		return nil, p.err
	}
	return readmodel.Row(row), nil
}

// config is HomeConfig parsed the way config/home.py, config/transcription_pending.py,
// config/historical_tier.py, config/enrichment.py and config/summary_guarantee.py read it.
type config struct {
	recordingReads                                                               bool
	stepEnabled, emptyOutputNoise, settledEmptyWire, presentationGate, queueHold bool
	sealWait, pendingRetry, staleEmptyNoise, historicalOpen, firstWeek           bool
	processingMaxAge, transcriptionMaxAge, deadlineSeconds                       int64
	ageGateSeconds                                                               float64
}

// projector holds one call's config and clock, and the first place Python would raise.
type projector struct {
	cfg config
	now time.Time
	err *RaiseError
}

func newProjector(env readmodel.HomeConfig, now time.Time) *projector {
	return &projector{cfg: parseConfig(env), now: micro(now)}
}

// raise records where Python raises. The first raise is the one reported; the projection
// goes on only so its code stays a straight copy of Python's, and its result is dropped.
func (p *projector) raise(reason string) {
	if p.err == nil {
		p.err = &RaiseError{Reason: reason}
	}
}

// StepEnabled also controls home_step on the unstored pending-audio row.
func StepEnabled(env readmodel.HomeConfig) bool {
	return defaultOn(env, "HOME_STEP_PROJECTION")
}

func parseConfig(env readmodel.HomeConfig) config {
	return config{
		recordingReads:      defaultOn(env, "GO_RECORDING_STATE_READS"),
		stepEnabled:         StepEnabled(env),
		emptyOutputNoise:    defaultOn(env, "HOME_EMPTY_OUTPUT_NOISE"),
		settledEmptyWire:    defaultOn(env, "HOME_SETTLED_EMPTY_WIRE_ENABLED"),
		presentationGate:    defaultOn(env, "HOME_TRANSCRIPTION_PRESENTATION_GATE"),
		queueHold:           defaultOn(env, "HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED"),
		sealWait:            defaultOn(env, "HOME_TRANSCRIPTION_SEAL_WAIT_ENABLED"),
		pendingRetry:        defaultOn(env, "CONVERSATION_PENDING_TRANSCRIPTION_RETRY_ENABLED"),
		staleEmptyNoise:     defaultOn(env, "HOME_STALE_EMPTY_CAPTURE_NOISE_ENABLED"),
		historicalOpen:      defaultOn(env, "HISTORICAL_SUMMARY_ON_OPEN_ENABLED"),
		firstWeek:           firstWeekEnabled(env),
		processingMaxAge:    positiveInt(env, "HOME_PROCESSING_MAX_AGE_SECONDS", 21600),
		transcriptionMaxAge: positiveInt(env, "HOME_TRANSCRIPTION_MAX_AGE_SECONDS", 86400),
		deadlineSeconds:     positiveInt(env, "HOME_TRANSCRIPTION_DEADLINE_SECONDS", 7200),
		ageGateSeconds:      ageGateSeconds(env),
	}
}

// defaultOn is config.refactor_modes.default_on: on unless set to a false word.
func defaultOn(env readmodel.HomeConfig, name string) bool {
	switch strings.ToLower(pyStrip(env[name])) {
	case "0", "false", "off", "no":
		return false
	}
	return true
}

// positiveInt is int(os.getenv(name, default)) where invalid or nonpositive keeps the default.
func positiveInt(env readmodel.HomeConfig, name string, fallback int64) int64 {
	raw, set := env[name]
	if !set {
		return fallback
	}
	n, ok := pyInt(raw)
	if !ok || n <= 0 {
		return fallback
	}
	return n
}

// ageGateSeconds is historical_tier.min_age_seconds over ENRICHMENT_MAX_AGE_HOURS; 0 is off.
func ageGateSeconds(env readmodel.HomeConfig) float64 {
	const fallback = 72 * 3600
	raw, set := env["ENRICHMENT_MAX_AGE_HOURS"]
	if !set {
		raw = "72"
	}
	hours, ok := pyFloat(raw)
	if !ok {
		return fallback
	}
	seconds := hours * 3600
	if hours < 0 || math.IsInf(seconds, 0) || math.IsNaN(seconds) {
		return fallback
	}
	return seconds
}

// firstWeekEnabled is summary_guarantee.first_week_enabled with no uid: the new parser serves
// only when CAPTURE_COVERAGE_MODE is "serve"; otherwise the legacy "== 'true'" read decides.
func firstWeekEnabled(env readmodel.HomeConfig) bool {
	const name = "FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED"
	if strings.ToLower(pyStrip(env["CAPTURE_COVERAGE_MODE"])) == "serve" {
		return defaultOn(env, name)
	}
	raw, set := env[name]
	if !set {
		raw = "true"
	}
	return strings.ToLower(pyStrip(raw)) == "true"
}

// classify is home_step.classify.
func (p *projector) classify(row map[string]any, showHeld bool) string {
	if state := p.checkpoint(row); state.Valid() {
		return recording.HomeStep(recording.Row{State: state})
	}
	if !p.cfg.stepEnabled {
		return ""
	}
	if p.emptyCaptureApplies(row) {
		return stepNoise
	}
	status := row[keyStatus]
	structured := p.structuredGet(row)
	titled := strNonBlank(structured[keyTitle])
	if status == statusProcessing || status == "merging" {
		return p.classifyProcessing(row, structured, status == statusProcessing, titled)
	}
	if status == stepFailed || row["tile_state"] == stepFailed {
		return stepFailed
	}
	if status != statusCompleted {
		return ""
	}
	if strNonBlank(row["user_title"]) || userCurated(row) {
		return stepReady
	}
	if p.holdApplies(row) {
		// Python evaluates deadline(row) before it looks at failed(row).
		if deadline := p.deadline(row); holdFailed(row) || !p.now.Before(deadline) {
			return stepFailed
		}
		return stepTranscribing
	}
	return p.classifyCompleted(row, structured, titled, showHeld)
}

func (p *projector) classifyProcessing(row, structured map[string]any, processing, titled bool) string {
	if anchor, ok := processingAnchor(row); ok && p.olderThan(anchor, float64(p.cfg.processingMaxAge)) {
		return stepFailed
	}
	if processing && truthy(row["v3_derived"]) && row["tile_state"] == "live" && titled {
		return stepReady
	}
	if untitledPending(structured) {
		return stepTranscribing
	}
	return stepWritingNotes
}

func (p *projector) classifyCompleted(row, structured map[string]any, titled, showHeld bool) string {
	if row["finalization_status"] == "dead_letter" || truthy(row[keySummaryRetryable]) ||
		truthy(row["record_upload_failed"]) {
		return stepFailed
	}
	provisional := structured["title_provenance"] == serverMinimum || row["summary_title_provenance"] == serverMinimum
	emptyOutput := p.cfg.emptyOutputNoise &&
		p.inSet(row["summary_blocked_reason"], "summary_blocked_reason",
			"empty_output_exhausted", "empty_output_lifetime_exhausted") &&
		!present(structured) && !summaryLanded(row) && !summaryOwed(row)
	if completedBelowFloor(row) || emptyOutput || (p.cfg.settledEmptyWire && p.emptyTerminalResult(row)) {
		return stepNoise
	}
	if provisional {
		return p.classifyProvisional(row, structured, showHeld)
	}
	if !titled && !strNonBlank(structured["overview"]) && !truthy(row[keyTranscripts]) {
		seconds := float64(legacyTranscriptionSeconds)
		anchor, ok := asTime(row["finished_at"])
		if p.cfg.queueHold {
			seconds = float64(p.cfg.transcriptionMaxAge)
			anchor, ok = p.waitStartedAt(row, homePrefix)
		}
		if ok && p.olderThan(anchor, seconds) {
			return stepFailed
		}
		return stepTranscribing
	}
	return stepReady
}

func (p *projector) classifyProvisional(row, structured map[string]any, showHeld bool) string {
	if (summaryOwed(row) && !p.repairWindowClosed(row)) || (showHeld && p.heldForNotes(row)) {
		return stepWritingNotes
	}
	if summaryLanded(row) {
		return stepReady
	}
	if structured["title_provenance"] != serverMinimum && !truthy(row["summary_blocked_reason"]) {
		return stepReady
	}
	return stepNoise
}

// processingAnchor is the capture end, else creation, but never before the audio arrived or the
// running notes pass began.
func processingAnchor(row map[string]any) (time.Time, bool) {
	anchor, ok := asTime(row["finished_at"])
	if !ok {
		anchor, ok = asTime(row["created_at"])
	}
	for _, key := range []string{"arrival_at", "v3_process_started_at"} {
		if at, has := asTime(row[key]); ok && has && at.After(anchor) {
			anchor = at
		}
	}
	return anchor, ok
}

func (p *projector) olderThan(moment time.Time, seconds float64) bool {
	return p.secondsSince(moment) >= seconds
}

// secondsSince is timedelta.total_seconds() of now - moment, exact to the microsecond.
func (p *projector) secondsSince(moment time.Time) float64 {
	return float64(microsOf(p.now)-microsOf(moment)) / 1e6
}

// FolderRow applies the list redaction to a prepared, history-filtered folder row.
func FolderRow(row readmodel.Row, now time.Time) (readmodel.Served, error) {
	p := newProjector(nil, now)
	p.redactForList(row)
	if p.err != nil {
		return nil, p.err
	}
	return readmodel.Served(row), nil
}

func (p *projector) checkpoint(row map[string]any) recording.State {
	if !p.cfg.recordingReads {
		return ""
	}
	state, ok := row["go_recording_state"].(string)
	if !ok {
		return ""
	}
	return recording.State(state)
}

func (p *projector) projectRecording(row map[string]any) bool {
	state := p.checkpoint(row)
	if !state.Valid() {
		return false
	}
	if step := recording.HomeStep(recording.Row{State: state}); step != "" {
		row[keyHomeStep] = step
		row["allowance_held"] = state == recording.Held
		if state == recording.Held {
			row["transcription_admission"] = "allowance_held"
		}
		if state == recording.Failed {
			row[keyStatus], row["tile_state"] = statusCompleted, stepFailed
		}
	}
	return true
}
