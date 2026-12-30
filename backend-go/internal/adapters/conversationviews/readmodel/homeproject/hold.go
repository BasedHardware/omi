package homeproject

// Empty captures, settled-empty titles and the bounded transcription wait (transcribing_hold.py).

import (
	"maps"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// emptyCaptureApplies is empty_capture.applies.
func (p *projector) emptyCaptureApplies(row map[string]any) bool {
	if !p.cfg.staleEmptyNoise || row[keyStatus] != "in_progress" || row["record_lane_owner"] != "batch_live_v1" ||
		!isFalse(row["has_content"]) || userCurated(row) {
		return false
	}
	structured := p.structuredGet(row)
	if present(structured) || validTitle(structured[keyTitle]) != "" || summaryOwed(row) {
		return false
	}
	for _, key := range []string{
		keyTranscripts, "record_projection_revision", "record_audio_partial", "record_upload_failed",
		"record_upload_sessions", "record_admitted_at", "home_transcription_queue_observed_at", "deleted",
		"discarded", "is_locked", "sync_merged_into", "summary_output_present", "summary_completed_at",
		"sync_content_revision",
	} {
		if truthy(row[key]) {
			return false
		}
	}
	if row["server_batch_audio_start"] != nil || row["server_batch_audio_end"] != nil ||
		row["finalization_status"] == "dead_letter" {
		return false
	}
	return p.emptyCaptureExpired(row)
}

func (p *projector) emptyCaptureExpired(row map[string]any) bool {
	for _, key := range []string{"home_transcription_deadline_at", "episode_transcription_deadline_at"} {
		if deadline, ok := asTime(row[key]); ok && deadline.After(p.now) {
			return false
		}
	}
	var anchor time.Time
	found := false
	for _, key := range []string{"home_transcription_pending_at", "episode_transcription_pending_at"} {
		if t, ok := asTime(row[key]); ok && (!found || t.After(anchor)) {
			anchor, found = t, true
		}
	}
	if !found {
		return false
	}
	bound := p.cfg.deadlineSeconds
	if isTrue(row["server_batch_audio_received"]) && !isTrue(row["server_batch_audio_closed"]) {
		bound = p.cfg.transcriptionMaxAge
	}
	return p.secondsSince(anchor) >= float64(bound)
}

// emptyCaptureProject is empty_capture.project; it reports whether it rewrote the row.
func (p *projector) emptyCaptureProject(row map[string]any) bool {
	if !p.emptyCaptureApplies(row) {
		return false
	}
	row[keyStatus] = statusCompleted
	if p.cfg.stepEnabled {
		row[keyHomeStep] = stepNoise
	}
	row[keySummaryRetryable] = false
	p.setTitle(row, noSummaryTitle)
	return true
}

// legacyEmptyWire is legacy_empty_wire.project.
func (p *projector) legacyEmptyWire(row map[string]any, noise bool) {
	if !noise || !p.cfg.settledEmptyWire || !p.emptyTerminalResult(row) {
		return
	}
	if validTitle(p.structuredGet(row)[keyTitle]) != "" {
		return
	}
	p.setTitle(row, noSummaryTitle)
}

// emptyTerminalResult is legacy_empty_wire.empty_terminal_result.
func (p *projector) emptyTerminalResult(row map[string]any) bool {
	if row[keyStatus] != statusCompleted || !p.sttTerminal(row) {
		return false
	}
	for _, s := range p.iterate(row[keyTranscripts], keyTranscripts) {
		if m, ok := asMap(s); ok && strNonBlank(m["text"]) {
			return false
		}
	}
	return !present(structuredOf(row)) && !summaryLanded(row) && !summaryOwed(row)
}

// sttTerminal is batch_pipeline.empty_transcription.terminal.
func (p *projector) sttTerminal(row map[string]any) bool {
	receipt, ok := asMap(row["record_transcription_empty"])
	if !ok || !pyEq(receipt["version"], int64(1)) || !truthy(row["record_projection_revision"]) ||
		!pyEq(receipt["projection_revision"], row["record_projection_revision"]) ||
		!pyEq(receipt["pending_generation"],
			[]any{row["home_transcription_pending_at"], row["episode_transcription_pending_at"]}) ||
		truthy(row["record_upload_sessions"]) || truthy(row["record_audio_partial"]) {
		return false
	}
	start, end, ok := audioSpan(row)
	if !ok || end <= start {
		return false
	}
	for _, s := range p.iterate(receipt["spans"], "receipt_spans") {
		span, ok := asMap(s)
		if !ok {
			continue
		}
		a, aok := exactNumber(span["start"])
		b, bok := exactNumber(span["end"])
		if aok && bok && a <= start+1e-6 && b >= end-1e-6 {
			return true
		}
	}
	return false
}

func audioSpan(row map[string]any) (start, end float64, ok bool) {
	var a, b any
	switch {
	case isTrue(row["server_batch_audio_closed"]):
		a, b = row["server_batch_audio_start"], row["server_batch_audio_end"]
	case isTrue(row["record_audio_closed"]):
		if t, ok := asTime(row["started_at"]); ok {
			a = timestamp(t)
		}
		if t, ok := asTime(row["finished_at"]); ok {
			b = timestamp(t)
		}
	default:
		return 0, 0, false
	}
	start, aok := number(a)
	end, bok := number(b)
	if !aok || !bok || !finite(start) || !finite(end) {
		return 0, 0, false
	}
	return start, end, true
}

// exactNumber is type(v) in (int, float) and math.isfinite(v).
func exactNumber(v any) (float64, bool) {
	f, ok := number(v)
	return f, ok && finite(f)
}

// holdProject is transcribing_hold.project.
func (p *projector) holdProject(row map[string]any, homeList bool, adm *readmodel.Admission) {
	if p.projectRecording(row) {
		return
	}
	if p.emptyCaptureProject(row) {
		return
	}
	receiptFailed := holdFailed(row)
	if receiptFailed && p.retryPending(row) {
		row["transcription_wait"] = stepFailed
	}
	var admission *string
	if adm != nil && p.pendingAdmission(row) {
		value := string(*adm)
		admission = &value
	}
	switch {
	case admission != nil && *admission == statusProcessing:
		p.holdAdmitted(row, *admission, homeList)
	case !p.holdApplies(row):
		placeholderTitleWire(row, homeList && p.cfg.stepEnabled && row[keyHomeStep] == stepReady)
		if admission != nil && *admission == "allowance_held" {
			row[keySummaryRetryable] = false
			row["transcription_admission"] = *admission
		}
	default:
		p.holdPresent(row, receiptFailed, admission)
	}
}

// holdAdmitted is the admission == 'processing' answer.
func (p *projector) holdAdmitted(row map[string]any, admission string, homeList bool) {
	title := row["user_title"]
	if !truthy(title) {
		title = transcribingTitle
	}
	row[keyStatus] = statusProcessing
	p.setTitle(row, title)
	row[keySummaryRetryable] = false
	row["transcription_admission"] = admission
	if homeList && p.cfg.stepEnabled {
		row[keyHomeStep] = stepTranscribing
	}
}

// holdPresent is the bounded wait's Transcribing… or Couldn't transcribe answer.
func (p *projector) holdPresent(row map[string]any, receiptFailed bool, admission *string) {
	deadline := p.deadline(row)
	failed := receiptFailed || !p.now.Before(deadline)
	row[keyStatus] = statusProcessing
	p.setTitle(row, transcribingTitle)
	if failed {
		row[keyStatus] = statusCompleted
		p.setTitle(row, failedTitle)
	}
	if p.cfg.queueHold && !receiptFailed {
		row[keySummaryRetryable] = false
	}
	if failed && !receiptFailed {
		row["transcription_wait"] = "overdue"
	}
	if admission != nil {
		row["transcription_admission"] = *admission
	}
}

// holdApplies is transcribing_hold.applies (stored=False).
func (p *projector) holdApplies(row map[string]any) bool {
	return p.unprojectedBatchCapture(row) && p.hasWaitClock(row) && !strNonBlank(row["user_title"]) &&
		untitledPending(structuredOf(row))
}

func (p *projector) unprojectedBatchCapture(row map[string]any) bool {
	return p.cfg.presentationGate && row[keyStatus] == statusCompleted && p.batchOwned(row) &&
		!truthy(row["record_projection_revision"]) && !truthy(row[keyTranscripts])
}

func (p *projector) hasWaitClock(row map[string]any) bool {
	if _, ok := asTime(row["home_transcription_deadline_at"]); ok {
		return true
	}
	_, ok := asTime(row["episode_transcription_deadline_at"])
	return ok && p.cfg.sealWait && p.cfg.queueHold
}

func (p *projector) batchOwned(row map[string]any) bool {
	return p.inSet(row["record_lane_owner"], "record_lane_owner", "batch_live_v1", "batch_sync_v1")
}

// holdFailed is transcribing_hold.failed.
func holdFailed(row map[string]any) bool {
	return row[keyStatus] == stepFailed || truthy(row["record_upload_failed"]) ||
		row["finalization_status"] == "dead_letter"
}

// waitStartedAt is transcribing_hold.wait_started_at.
func (p *projector) waitStartedAt(row map[string]any, prefix string) (time.Time, bool) {
	for _, key := range []string{prefix + "_pending_at", prefix + "_deadline_at", "created_at"} {
		anchor, ok := clockValue(row[key])
		if !ok {
			continue
		}
		if strings.HasSuffix(key, "_deadline_at") {
			anchor = p.addSeconds(anchor, -p.cfg.deadlineSeconds)
		}
		return anchor, true
	}
	return time.Time{}, false
}

// deadline is transcribing_hold.deadline. Its callers run it only when holdApplies, where
// Python's ValueError (no server timestamp) cannot happen: a wait clock is a datetime.
func (p *projector) deadline(row map[string]any) time.Time {
	prefix := homePrefix
	if _, episode := asTime(row["episode_transcription_deadline_at"]); episode && p.cfg.sealWait &&
		!truthy(row["home_transcription_pending_at"]) && !truthy(row["home_transcription_deadline_at"]) {
		prefix = episodePrefix
	}
	if !p.cfg.queueHold {
		t, _ := clockValue(row[prefix+"_deadline_at"])
		return t
	}
	anchor, _ := p.waitStartedAt(row, prefix)
	if p.cfg.sealWait {
		for _, key := range []string{"record_admitted_at", "home_transcription_queue_observed_at"} {
			if admitted, ok := fromTimestamp(row[key]); ok && admitted.After(anchor) {
				anchor = admitted
			}
		}
	}
	return p.addSeconds(anchor, p.cfg.transcriptionMaxAge)
}

// fromTimestamp is datetime.fromtimestamp(v, timezone.utc) for a positive finite number,
// rounded half to even to the microsecond; false where Python skips the value.
func fromTimestamp(v any) (time.Time, bool) {
	switch n := v.(type) {
	case int64:
		if n > 0 && n <= maxPythonTimestamp {
			return time.Unix(n, 0).UTC(), true
		}
	case int:
		return fromTimestamp(int64(n))
	case float64:
		if !finite(n) || n <= 0 {
			return time.Time{}, false
		}
		whole, frac := math.Modf(n)
		us := math.RoundToEven(frac * 1e6)
		if us >= 1e6 {
			us -= 1e6
			whole++
		}
		if whole <= maxPythonTimestamp {
			return time.Unix(int64(whole), int64(us)*1000).UTC(), true
		}
	}
	return time.Time{}, false
}

// retryPending is transcribing_hold.retry_pending, in Python's order: the owner and status
// set lookups raise on a dict or list value.
func (p *projector) retryPending(row map[string]any) bool {
	if !p.cfg.pendingRetry || !p.batchOwned(row) ||
		!p.inSet(row[keyStatus], keyStatus, statusCompleted, "in_progress", statusProcessing, stepFailed) {
		return false
	}
	_, home := asTime(row["home_transcription_deadline_at"])
	_, episode := asTime(row["episode_transcription_deadline_at"])
	return (home || episode) && !truthy(row["record_projection_revision"]) && !truthy(row[keyTranscripts])
}

// pendingAdmission is transcribing_hold._pending_admission.
func (p *projector) pendingAdmission(row map[string]any) bool {
	if truthy(row["deleted"]) || truthy(row["discarded"]) || truthy(row["is_locked"]) || holdFailed(row) ||
		!p.unprojectedBatchCapture(row) || summaryLanded(row) {
		return false
	}
	if !p.hasWaitClock(row) && !isTrue(row["record_audio_closed"]) && !isTrue(row["server_batch_audio_closed"]) &&
		!truthy(row["record_admitted_at"]) && !truthy(row["home_transcription_queue_observed_at"]) {
		return false
	}
	structured := row[keyStructured]
	if !truthy(structured) {
		structured = map[string]any{}
	}
	if m, ok := asMap(structured); ok && strNonBlank(row["user_title"]) {
		untitled := maps.Clone(m)
		untitled[keyTitle] = ""
		structured = untitled
	}
	return notesPending(structured)
}

// placeholderTitleWire is home_titles.placeholder_title_wire.
func placeholderTitleWire(row map[string]any, labelRecording bool) {
	structured, ok := asMap(row[keyStructured])
	if !ok || !isFallbackTitle(structured[keyTitle]) || strNonBlank(row["user_title"]) || !notesPending(structured) {
		return
	}
	title := ""
	if labelRecording && truthy(row["record_projection_revision"]) && !truthy(row["is_locked"]) {
		title = recordingLabel
	}
	structured[keyTitle] = title
}
