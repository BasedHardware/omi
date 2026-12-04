package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"maps"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type replayLog struct {
	sid, previous string
	seq           int64
	late          bool
	capture       float64
	result        batch.ResultReceipt
}

func (k *kernel) observe(ctx context.Context) error {
	if k.assignmentError != nil {
		return k.assignmentError
	}
	for _, uid := range slices.Sorted(maps.Values(k.Owners())) {
		rows, err := k.pool.Query(ctx, `/* replay-observe */ SELECT unit_id, previous_unit, log_sequence, late_capture, capture_at_s, result
			FROM batch_units WHERE uid=$1 AND log_sequence>$2 ORDER BY log_sequence`, uid, k.last[uid])
		if err != nil {
			return err
		}
		items, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (replayLog, error) {
			var l replayLog
			scanErr := row.Scan(&l.sid, &l.previous, &l.seq, &l.late, &l.capture, &l.result)
			return l, scanErr
		})
		if err != nil {
			return err
		}
		k.committed += len(items)
		for _, l := range items {
			var predecessor any
			if l.previous != "" {
				predecessor = l.previous
			}
			k.Emit(uid, "unit", l.sid, "merge_commit", "committed", map[string]any{"log_sequence": l.seq, "predecessor": predecessor, "late": l.late}, nil)
			if err := k.observeProjection(ctx, uid, l); err != nil {
				return err
			}
			k.last[uid] = l.seq
		}
	}
	return nil
}

func (k *kernel) observeProjection(ctx context.Context, uid string, l replayLog) error {
	for _, u := range k.uploads {
		for _, unit := range u.Units {
			if unit.Key.SegmentID == l.sid && u.OwnerID == uid {
				return k.readProjection(ctx, u, l)
			}
		}
	}
	return nil
}

func (k *kernel) readProjection(ctx context.Context, u batch.Upload, l replayLog) error {
	var settled, held bool
	var partIDs = []string{}
	err := k.observeUpload(ctx, u, func(_ *docstore.Tx, row map[string]any) error {
		goRow := object(row, "batch_go")
		settled, held, partIDs = false, false, []string{}
		for _, key := range slices.Sorted(maps.Keys(object(goRow, "parts"))) {
			sid, partID, _ := strings.Cut(key, ":")
			if sid != l.sid {
				continue
			}
			part := object(object(goRow, "parts"), key)
			settled = true
			held = held || stringField(part, "disposition") == string(batch.PartHeld)
			if stringField(part, "disposition") == string(batch.PartAssigned) {
				partIDs = append(partIDs, partID)
			}
		}
		return nil
	})
	if err == nil && settled {
		boundary, disposition := "projection_assign", "assigned"
		if held {
			boundary, disposition = "projection_hold", "held"
		}
		k.Emit(u.OwnerID, "unit", l.sid, boundary, disposition, map[string]any{"part_ids": partIDs}, nil)
		if !held {
			shared := map[string]any{"part_ids": partIDs}
			if l.result.SpeechSeconds != nil {
				shared["measured_s"] = formatSeconds(*l.result.SpeechSeconds)
			}
			k.Emit(u.OwnerID, "unit", l.sid, "projection_part", "appended", shared, nil)
		}
		for _, edit := range k.edits[l.sid] {
			k.EmitEdit(u.OwnerID, l.sid, edit)
		}
		delete(k.edits, l.sid)
	}
	return err
}

// recordAssignment wraps the real atomic writer. Keep the last transaction's
// logical patch only after the writer confirms a new durable receipt.
func (k *kernel) recordAssignment(store batchconv.Store) assignmentRecorder {
	return assignmentRecorder{kernel: k, store: store}
}

type assignmentRecorder struct {
	kernel *kernel
	store  batchconv.Store
}

func (r assignmentRecorder) AssignPart(ctx context.Context, g queue.Guarded, input batch.AssignmentInput, assign batch.ProjectionAssignment) (batch.AssignmentReceipt, error) {
	var edits []batchcompare.Edit
	var evidenceErr error
	receipt, err := r.store.AssignPart(ctx, g, input, func(in batch.AssignmentInput) (batch.AssignmentPlan, error) {
		plan, err := assign(in)
		if err == nil && len(plan.PointReads) == 0 {
			sid := in.Snapshot.Unit.Key.SegmentID
			interval, _ := r.kernel.Interval(sid)
			start, parseErr := strconv.ParseFloat(interval[0], 64)
			if parseErr != nil {
				evidenceErr = parseErr
			} else {
				edits, evidenceErr = assignmentEdits(in, plan, in.Snapshot.Unit.Position.CaptureAt-start)
			}
		}
		return plan, err
	})
	if err != nil {
		r.kernel.assignmentFailure = err
		return receipt, err
	}
	if !receipt.Changed {
		return receipt, nil
	}
	sid := input.Snapshot.Unit.Key.SegmentID
	r.kernel.edits[sid] = append(r.kernel.edits[sid], edits...)
	if evidenceErr != nil {
		r.kernel.assignmentError = evidenceErr
	}
	return receipt, nil
}

func assignmentEdits(input batch.AssignmentInput, plan batch.AssignmentPlan, uploadStart float64) ([]batchcompare.Edit, error) {
	var edits []batchcompare.Edit
	for _, mutation := range plan.Group.Mutations {
		if mutation.Row.Collection != "conversations" {
			continue
		}
		edit, err := assignmentEdit(input, mutation, uploadStart)
		if err != nil {
			return nil, err
		}
		edits = append(edits, edit)
	}
	return edits, nil
}

func assignmentEdit(input batch.AssignmentInput, mutation batch.ConversationMutation, uploadStart float64) (batchcompare.Edit, error) {
	var edit batchcompare.Edit
	fields := make(map[string]any, len(mutation.Fields)+1)
	for name, raw := range mutation.Fields {
		var val any
		if err := json.Unmarshal(raw, &val); err != nil {
			return edit, err
		}
		fields[name] = val
	}
	edit = batchcompare.Edit{Conversation: mutation.Row.ID, Op: "append_parts",
		Units: []string{input.Snapshot.Unit.Key.SegmentID}, Parts: []string{input.Part.ID},
		FieldsSet: slices.Sorted(maps.Keys(fields)), StatusValues: []string{}, SpeechS: formatSeconds(input.Part.SpeechSeconds)}
	if v := stringField(fields, "status"); v != "" {
		edit.StatusValues = append(edit.StatusValues, v)
	}
	if _, measured := fields["transcript_segments"]; measured {
		if _, changed := fields["started_at"]; !changed {
			if err := useWitnessStart(fields, mutation.Row, input.ReadSet.Documents); err != nil {
				return edit, err
			}
		}
		var err error
		edit.Transcript, err = transcriptDigest(input.Snapshot.Unit.Key.OwnerID, uploadStart, fields)
		return edit, err
	}
	return edit, nil
}

func useWitnessStart(fields map[string]any, row batch.ConversationRow, documents []batch.ConversationDocument) error {
	for _, document := range documents {
		if document.Row == row && document.Fields["started_at"] != nil {
			var started string
			if err := json.Unmarshal(document.Fields["started_at"], &started); err != nil {
				return err
			}
			fields["started_at"] = started
		}
	}
	return nil
}

func transcriptDigest(owner string, uploadStart float64, conv map[string]any) (string, error) {
	t, err := time.Parse(time.RFC3339Nano, stringField(conv, "started_at"))
	if err != nil {
		return "", err
	}
	offset := float64(t.UnixNano())/1e9 - uploadStart
	raw := replayValue[[]any](conv["transcript_segments"])
	segments := make([]map[string]any, 0, len(raw))
	for _, v := range raw {
		seg := replayValue[map[string]any](v)
		speaker := stringField(seg, "speaker")
		if speaker == "" {
			speaker = "SPEAKER_00"
		}
		user := replayValue[bool](seg["is_user"])
		segments = append(segments, map[string]any{"text": stringField(seg, "text"), "speaker": speaker, "is_user": user,
			"start": formatSeconds(number(seg["start"]) + offset), "end": formatSeconds(number(seg["end"]) + offset)})
	}
	payload, err := batchcompare.CanonicalJSON(segments)
	if err != nil {
		return "", err
	}
	mac := hmac.New(sha256.New, batchcompare.OwnerDigestKey([]byte("omi-batch-replay-v1-synthetic"), owner))
	_, err = mac.Write(payload)
	return hex.EncodeToString(mac.Sum(nil)), err
}

func (k *kernel) observeUpload(ctx context.Context, u batch.Upload, fn func(*docstore.Tx, map[string]any) error) error {
	return k.queue.Tenant(ctx, u.OwnerID, func(scope *queue.Scope) error {
		return k.observer.Fenced(ctx, scope.Admitting(), u.OwnerID, func(tx *docstore.Tx) error {
			ref, err := docstore.Doc("users", u.OwnerID, replayLedger, u.ContentID)
			if err != nil {
				return err
			}
			var row map[string]any
			found, err := tx.Get(ref, &row)
			if err != nil || !found {
				return err
			}
			return fn(tx, row)
		})
	})
}

func (k *kernel) checkpoint(ctx context.Context, index int) error {
	for _, ref := range slices.Sorted(maps.Keys(k.uploads)) {
		u := k.uploads[ref]
		status, poll := "processing", "retry"
		issued := map[string]any{"job": u.UploadID}
		if k.erased[u.OwnerID] {
			status, poll, issued = "erased", "terminal", nil
		} else if err := k.observeUpload(ctx, u, func(_ *docstore.Tx, row map[string]any) error {
			view := object(object(row, "batch_go"), "status")
			if live := stringField(view, "status"); live == "completed" || live == "failed" {
				status, poll = live, "terminal"
			}
			if status == "completed" && k.completed[u.ContentID] != status {
				charged := formatSeconds(number(row["usage_committed_seconds"]))
				k.Emit(u.OwnerID, "upload", u.ContentID, "upload_complete", "completed",
					map[string]any{"completion_state": "completed", "erased_siblings": 0}, nil)
				k.Emit(u.OwnerID, "upload", u.ContentID, "usage_commit", "committed", map[string]any{"charged_s": charged}, nil)
				k.completed[u.ContentID] = status
			}
			return nil
		}); err != nil {
			return err
		}
		k.EmitStatus(u.OwnerID, u.ContentID, status, poll, index, issued)
		k.RecordEvidence(k.unsupported...)
	}
	return nil
}

func object(row map[string]any, key string) map[string]any {
	return replayValue[map[string]any](row[key])
}

func stringField(row map[string]any, key string) string {
	return replayValue[string](row[key])
}

func replayValue[T any](raw any) T {
	value, ok := raw.(T)
	if ok {
		return value
	}
	var zero T
	return zero
}

func number(v any) float64 {
	switch n := v.(type) {
	case int64:
		return float64(n)
	case float64:
		return n
	default:
		return 0
	}
}

func formatSeconds(n float64) string { return strconv.FormatFloat(n, 'f', 3, 64) }
