package pushdrecord

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/audiospans"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
)

// Only a previously admitted chase can retire its own expired park.
// A zero retry time keeps the stricter admission rule for maintenance.
func recoveryBlocked(lease map[string]any, retryAt time.Time) bool {
	for _, k := range []string{"v3_blocked_head", "v3_size_quarantine", "v3_set_aside_reason", "paused", "guarded"} {
		if truthy(lease[k]) {
			return true
		}
	}
	if retryAt.IsZero() {
		return truthy(lease["v3_blocked_count"]) || truthy(lease["v3_blocked_reason"]) || truthy(lease["v3_blocked_since"]) || truthy(lease["v3_backoff_until"])
	}
	until, ok := lease["v3_backoff_until"].(time.Time)
	return lease["v3_backoff_until"] != nil && (!ok || until.After(retryAt))
}

func protected(f row) bool {
	return !eligible(f) || truthy(f["deleted"]) || truthy(f["is_deleted"]) || truthy(f["is_locked"]) || truthy(f["sync_merged_into"]) || f["data_protection_level"] == "private" || truthy(f["deleted_spans"]) || f["retained_without_transcription_at"] != nil
}

// Guard reads the lease and every retained deletion marker in the write transaction.
// An incomplete history, missing clocks or an overfull page cannot authorize recovery.
func Guard(tx *docstore.Tx, uid string, f map[string]any) (bool, error) {
	return guard(tx, uid, f, time.Time{})
}

func guard(tx *docstore.Tx, uid string, f map[string]any, retryAt time.Time) (bool, error) {
	if protected(f) {
		return false, nil
	}
	_, hold, e := readRow(tx, "legal_holds", uid)
	if e != nil || hold != nil && hold["active"] != false {
		return false, e
	}
	if _, e = recoveryGeneration(tx, uid, f); e != nil {
		return false, e
	}
	_, lease, e := readRow(tx, "users", uid, "conversation_v3_leases", "builder")
	if e != nil || recoveryBlocked(lease, retryAt) {
		return false, e
	}
	user, e := docstore.Doc("users", uid)
	if e != nil {
		return false, e
	}
	markers, e := tx.ScanChildren(user, docstore.GroupScan{Collection: "deleted_conversations", Fields: []string{"started_at", "finished_at", "deleted_at", "has_merged_sources"}, Limit: 501})
	if e != nil || len(markers) > 500 {
		return false, e
	}
	return clearSpan(f, markers), nil
}

func clearSpan(f row, markers []docstore.ScanRow) bool {
	start, end := timestamp(f["started_at"]), timestamp(f["finished_at"])
	if start <= 0 || end < start {
		return false
	}
	for _, m := range markers {
		lo, hi := timestamp(m.Fields["started_at"]), timestamp(m.Fields["finished_at"])
		if hi == 0 {
			hi = timestamp(m.Fields["deleted_at"])
		}
		if lo <= 0 || hi < lo || truthy(m.Fields["has_merged_sources"]) || lo <= end && hi >= start {
			return false
		}
	}
	return true
}

func tailEnd(f row, uid, cid string) float64 {
	files := ledgerField[[]any](f, "audio_files")
	var end float64
	for _, v := range files {
		file, ok := v.(row)
		if !ok || file["uid"] != uid || file["conversation_id"] != cid || !truthy(file["id"]) {
			continue
		}
		// A damaged span list proves no tail.
		file, err := audiospans.File(file, nil)
		if err != nil {
			continue
		}
		spans := ledgerField[[]any](file, "chunk_spans")
		for _, raw := range spans {
			span, valid := raw.(row)
			if !valid {
				continue
			}
			if start, stop := timestamp(span["start"]), timestamp(span["end"]); start > 0 && stop > start && start < timestamp(f["finished_at"]) && stop > timestamp(f["started_at"]) {
				end = max(end, stop)
			}
		}
	}
	return end
}

func decideDue(f row, uid, cid string, p PodProof, now time.Time, bytes int64) string {
	if f == nil {
		return "missing"
	}
	if f["record_seal_engine"] != "go" || protected(f) || truthy(f["uses_custom_stt"]) || truthy(f[partialField]) || truthy(f["record_upload_failed"]) {
		return "held"
	}
	end := timestamp(f["finished_at"])
	if end <= 0 || end > epoch(p.At)-300 || !p.stopped(f, now) {
		return "live"
	}
	if f["status"] != "in_progress" && f["status"] != "completed" {
		return "held"
	}
	if f["record_lane_owner"] == "batch_live_v1" {
		tail := tailEnd(f, uid, cid)
		if tail <= 0 {
			if f["has_content"] != true && !batchEvidence(f) && hasNoAudio(f, bytes) {
				return "no_audio"
			}
			return "missing"
		}
		// Stored spans are rounded to a millisecond, the finish is not.
		if tail+0.001 < end {
			if epoch(now)-end >= 86400 {
				return "partial"
			}
			return "waiting"
		}
		return "sealed"
	}
	return streamOutcome(f, bytes)
}

func streamOutcome(f row, bytes int64) string {
	if f["status"] == "completed" && f["go_record_chase"] == true && f[closedField] == true {
		if f["record_transcription_empty"] == true && bytes == 0 {
			return "no_audio"
		}
		if f["has_content"] == true {
			return "words_saved"
		}
	}
	if f["status"] != "in_progress" || f["record_lane_owner"] == "batch_sync_v1" {
		return "held"
	}
	segments, ok := f["transcript_segments"].([]any)
	if !ok && f["transcript_segments"] != nil {
		return "held"
	}
	if len(segments) > 0 {
		return "words_saved"
	}
	if hasNoAudio(f, bytes) {
		return "no_audio"
	}
	return "missing"
}

// hasNoAudio needs every audio field empty and a readable, empty transcript.
func hasNoAudio(f row, bytes int64) bool {
	segments, ok := f["transcript_segments"].([]any)
	return (ok || f["transcript_segments"] == nil) && len(segments) == 0 &&
		bytes == 0 && !truthy(f["audio_files"]) && !truthy(f["server_batch_audio_received"]) && number(f["audio_bytes"]) == 0
}

// batchEvidence finds sound, words, or an undrained upload session a batch recording keeps outside
// its manifest: an open or abandoned upload token, committed archive bounds, a phone's own copy,
// an upload Go transcribes, or words stored in parts. A drained upload (record_upload_revision
// with an empty record_upload_sessions map and no audio) is not evidence of audio.
func batchEvidence(f row) bool {
	return truthy(f[sessionsField]) ||
		f["server_batch_audio_start"] != nil || f["server_batch_audio_end"] != nil || truthy(f["record_wal_handoff_present"]) ||
		truthy(f["sync_batch_session_id"]) || truthy(f["transcript_parts_present"])
}

// revealEmpty replaces a stored transcript that decodes to no segments with an empty one.
// A batch recording is created with an encoded "[]". Anything unreadable stays as it is.
func (s Store) revealEmpty(uid string, f row) {
	if f["record_lane_owner"] != "batch_live_v1" {
		return
	}
	switch f["transcript_segments"].(type) {
	case string, []byte:
	default:
		return
	}
	segments, err := transcriptparts.ReadTenantSegments(nil, s.Config.Codec, uid, "", f)
	if err == nil && len(segments) == 0 {
		f["transcript_segments"] = segments
	}
}

// DueOutcome is one pass over a due recording.
type DueOutcome struct {
	Outcome string // A closed metric label.
	// NotGoOwner explains a "held" that no later pass can change, because the sealer is
	// chosen once. A chase never sets it: the recording is chased again once it is closed.
	NotGoOwner bool
}

// RecoverDue never deletes an object or a claim. Only this owner's exact
// tombstone can cancel an obligation. Missing documents stay due.
func (s Store) RecoverDue(ctx context.Context, uid, cid string, bytes int64, p PodProof, chase bool) (string, error) {
	due, e := s.RecoverDueDetail(ctx, uid, cid, bytes, p, chase)
	return due.Outcome, e
}

// RecoverDueDetail is RecoverDue with the reason a caller needs to schedule the next pass.
func (s Store) RecoverDueDetail(ctx context.Context, uid, cid string, bytes int64, p PodProof, chase bool) (DueOutcome, error) {
	var due DueOutcome
	e := s.Docs.Fenced(ctx, owner(uid), uid, func(tx *docstore.Tx) error {
		var err error
		due, err = s.recoverRecording(tx, uid, cid, bytes, p, chase)
		return err
	})
	return due, e
}

// RecoverRefused looks at a recording whose owner or session may not publish. It reads only the
// recording's tombstone: a deletion still ends the row, and everything else is held.
func (s Store) RecoverRefused(ctx context.Context, uid, cid string) (DueOutcome, error) {
	var due DueOutcome
	e := s.Docs.FencedRead(ctx, owner(uid), uid, func(tx *docstore.Tx) error {
		var err error
		due, _, err = s.stopped(tx, uid, cid)
		return err
	})
	if errors.Is(e, docstore.ErrOwnerDeleting) {
		return DueOutcome{Outcome: "held"}, nil // The account's wipe removes the row.
	}
	return due, e
}

// stopped reports a repair hold or a tombstone, which end a pass before it reads the recording.
// Otherwise its outcome is the "held" of a recording that may not advance.
func (s Store) stopped(tx *docstore.Tx, uid, cid string) (DueOutcome, bool, error) {
	held := DueOutcome{Outcome: "held"}
	if s.Config.Held.contains(uid, cid) {
		return held, true, nil
	}
	_, deleted, e := readRow(tx, "users", uid, "deleted_conversations", cid)
	if e != nil || deleted == nil {
		return held, false, e
	}
	switch deleted["delete_scope"] {
	case "conversation", "with_memories", "everything":
		return DueOutcome{Outcome: "erased"}, true, nil
	}
	return held, true, nil
}

func quiet(f row, now time.Time) bool { return epoch(now)-timestamp(f["finished_at"]) > 86400 }

func chaseCard(tx *docstore.Tx, ref docstore.Ref, uid string, f row, now time.Time, result *string) error {
	if f["recording"] != true || f["status"] != "completed" || f[closedField] == false || truthy(f[sessionsField]) || f["record_seal_engine"] == "python" {
		return nil
	}
	claims := ledgerField[[]any](f, "claims")
	if len(claims) > 100 {
		return nil
	}
	var quietCards []docstore.Ref
	complete := len(claims) > 0 && !truthy(f["v3_pending"])
	for _, v := range claims {
		cardRef, card, err := chaseSource(tx, uid, v)
		if err != nil || card == nil {
			return err
		}
		covered := card["v3_notes_written"] == true && timestamp(card["summary_covers_through"]) >= timestamp(card["finished_at"])
		if !covered && quiet(f, now) && card["v3_quiet_repair"] != true {
			sources := ledgerField[[]any](card, "v3_recording_ids")
			if len(sources) != 1 || !quiet(card, now) {
				return nil
			}
			quietCards = append(quietCards, cardRef)
		}
		complete = complete && covered
	}
	if complete {
		*result = "visible"
		return nil
	}
	return scheduleChase(tx, ref, f, now, result, quietCards, len(claims) == 0)
}

func scheduleChase(tx *docstore.Tx, ref docstore.Ref, f row, now time.Time, result *string, quietCards []docstore.Ref, unclaimed bool) error {
	for _, card := range quietCards {
		if e := tx.Update(card, row{"v3_quiet_repair": true}); e != nil {
			return e
		}
	}
	*result = "chase"
	patch := row{"go_record_chase": true}
	if quiet(f, now) {
		patch["v3_quiet_repair"] = true
	}
	if unclaimed {
		patch["v3_pending"] = true
	}
	if f["go_record_chase"] == true && (!quiet(f, now) || f["v3_quiet_repair"] == true) && (!unclaimed || f["v3_pending"] == true) {
		return nil
	}
	return tx.Update(ref, patch)
}

func (s Store) recoverRecording(tx *docstore.Tx, uid, cid string, bytes int64, p PodProof, chase bool) (DueOutcome, error) {
	held, done, e := s.stopped(tx, uid, cid)
	if done || e != nil {
		return held, e
	}
	ref, f, e := readRow(tx, "users", uid, "conversations", cid)
	if e != nil {
		return held, e
	}
	if f == nil {
		return DueOutcome{Outcome: "missing"}, nil
	}
	if !chase && f["record_seal_engine"] != "go" {
		return DueOutcome{Outcome: "held", NotGoOwner: true}, nil
	}
	// Late audio reopens a recording whose words are already saved. It needs a seal, not a card.
	chase = chase && f[closedField] != false
	var retryAt time.Time
	if chase && f["go_record_chase"] == true {
		retryAt = s.Clock.Now()
	}
	ok, e := guard(tx, uid, f, retryAt)
	if errors.Is(e, ErrRecord) {
		// The account refuses custody for now, as a legal hold does. Maintenance counts this
		// refusal by its error, so Guard keeps it. A failed read is still an error here.
		return held, nil
	}
	if !ok || e != nil {
		return held, e
	}
	gen, e := recoveryGeneration(tx, uid, f)
	if e != nil {
		return held, e
	}
	now := s.Clock.Now()
	if chase {
		result := "held"
		e = chaseCard(tx, ref, uid, f, now, &result)
		return DueOutcome{Outcome: result}, e
	}
	result, e := s.sealDue(tx, ref, uid, cid, f, p, now, bytes, gen)
	return DueOutcome{Outcome: result}, e
}

func (s Store) sealDue(tx *docstore.Tx, ref docstore.Ref, uid, cid string, f row, p PodProof, now time.Time, bytes, gen int64) (string, error) {
	ext := ledgerField[row](f, "external_data")
	if sid, ok := ext["recording_session_id"].(string); ok && sid != "" {
		_, session, e := readRow(tx, "users", uid, "recording_sessions", sid)
		if e != nil || session["conversation_id"] != cid || timestamp(session["lease_expires_at"]) <= 0 {
			return "held", e
		}
		if timestamp(session["lease_expires_at"]) >= epoch(p.At) {
			return "live", nil
		}
	}
	s.revealEmpty(uid, f)
	result := decideDue(f, uid, cid, p, now, bytes)
	if settledDue(f, result) {
		return result, nil
	}
	patch, err := s.duePatch(tx, uid, cid, f, result, gen, now)
	if err != nil || len(patch) == 0 {
		return result, err
	}
	if quiet(f, now) {
		patch["v3_quiet_repair"] = true
	}
	if !p.Fresh(s.Clock.Now()) {
		return result, ErrRecord
	}
	return result, updateRecording(tx, ref, uid, cid, patch)
}

// settledDue reports a seal Go has already written. A batch producer completes its own row
// without closing it, so the status alone proves nothing.
func settledDue(f row, result string) bool {
	if f["status"] != "completed" || f["go_record_chase"] != true || f[closedField] != true {
		return false
	}
	return result == "words_saved" || result == "no_audio" && f["record_transcription_empty"] == true
}

// stampSeal keeps the clocks commitSeal writes when a recording first closes.
func stampSeal(f, patch row, result string, now float64) {
	if truthy(f[closedField]) {
		return
	}
	patch["record_sealed_at"] = now
	if result == "sealed" && f["record_admitted_at"] == nil {
		patch["record_admitted_at"] = now
	}
}

func (s Store) duePatch(tx *docstore.Tx, uid, cid string, f row, result string, gen int64, now time.Time) (row, error) {
	patch := row{}
	switch result {
	case "partial":
		finish, ok := f["finished_at"].(time.Time)
		if !ok {
			return nil, ErrSchema
		}
		mark, e := partialMark(nil, finish, int64(number(f[revisionField])), epoch(now))
		if e != nil {
			return nil, e
		}
		patch[partialField] = mark
	case "words_saved", "no_audio", "sealed":
		patch["status"] = "completed"
		patch["go_record_chase"] = true
		patch[closedField] = true
		updateSessions(f, patch, row{})
		stampSeal(f, patch, result, epoch(now))
		switch result {
		case "sealed":
			if !s.validStage() {
				return nil, ErrSchema
			}
			if e := s.registerDue(tx, uid, cid, f, gen, epoch(now)); e != nil {
				return nil, e
			}
			if truthy(f[closedField]) && !truthy(f[sessionsField]) && f["go_record_chase"] == true && (!quiet(f, now) || f["v3_quiet_repair"] == true) {
				return row{}, nil
			}
		case "words_saved":
			patch["v3_pending"] = true
			patch["recording"] = true
			patch["has_content"] = true
		case "no_audio":
			patch["has_content"] = false
			patch["record_transcription_empty"] = true
		}
	default:
		return row{}, nil
	}
	return patch, nil
}

func chaseSource(tx *docstore.Tx, uid string, v any) (docstore.Ref, row, error) {
	claim, valid := v.(row)
	if !valid {
		return docstore.Ref{}, nil, nil
	}
	id := ledgerField[string](claim, "conversation_id")
	if id == "" {
		return docstore.Ref{}, nil, nil
	}
	_, gone, e := readRow(tx, "users", uid, "deleted_conversations", id)
	if e != nil || gone != nil {
		return docstore.Ref{}, nil, e
	}
	cardRef, card, e := readRow(tx, "users", uid, "conversations", id)
	if e != nil || protected(card) {
		return docstore.Ref{}, nil, e
	}
	if card["v3_derived"] != true || timestamp(card["finished_at"]) <= 0 {
		return docstore.Ref{}, nil, nil
	}
	return cardRef, card, nil
}
