package homeproject

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
)

// settleLegacyPlaceholder is home_titles.settle_legacy_placeholder where
// expired_legacy_placeholder holds. It reports whether it rewrote the row.
func (p *projector) settleLegacyPlaceholder(row map[string]any) bool {
	if !p.cfg.staleEmptyNoise || !rowvisible.ExpiredLegacyPlaceholder(row, p.now, rowvisible.WaitBounds{
		Closed: time.Duration(p.cfg.deadlineSeconds) * time.Second,
		Open:   time.Duration(p.cfg.transcriptionMaxAge) * time.Second,
	}) {
		return false
	}
	row[keyStatus] = statusCompleted
	if p.cfg.stepEnabled {
		row[keyHomeStep] = stepNoise
	}
	row[keySummaryRetryable] = false
	if _, ok := asMap(row[keyStructured]); !ok {
		row[keyStructured] = map[string]any{}
	}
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

// titleProject is home_titles.placeholder_title_wire: a Go recording checkpoint presents itself.
func (p *projector) titleProject(row map[string]any, labelRecording bool) {
	if !p.projectRecording(row) && !p.settleLegacyPlaceholder(row) {
		placeholderTitleWire(row, labelRecording)
	}
}

// placeholderTitleWire is the title half of home_titles.placeholder_title_wire.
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
