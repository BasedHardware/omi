package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"maps"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"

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
	for _, uid := range slices.Sorted(maps.Values(k.Owners())) {
		rows, err := k.pool.Query(ctx, `/* replay-observe */ SELECT unit_id, previous_unit, log_sequence, late_capture, capture_at_s, result
			FROM batch_units WHERE uid=$1 AND log_sequence>$2 ORDER BY log_sequence`, uid, k.last[uid])
		if err != nil {
			return err
		}
		items, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (replayLog, error) {
			var l replayLog
			err := row.Scan(&l.sid, &l.previous, &l.seq, &l.late, &l.capture, &l.result)
			return l, err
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
	var edit *batchcompare.Edit
	var partIDs []string
	var assigned bool
	err := k.observeUpload(ctx, u, func(tx *docstore.Tx, row map[string]any) error {
		goRow := object(row, "batch_go")
		partIDs, assigned = nil, false
		parts := object(goRow, "parts")
		var ids []string
		var conversation string
		for _, key := range slices.Sorted(maps.Keys(parts)) {
			sid, partID, _ := strings.Cut(key, ":")
			if sid != l.sid {
				continue
			}
			part := object(parts, key)
			partIDs = append(partIDs, partID)
			assigned = true
			if id := stringField(part, "conversation_id"); id != "" {
				conversation = id
				ids = append(ids, partID)
			}
		}
		if conversation == "" {
			return nil
		}
		ref, err := docstore.Doc("users", u.OwnerID, "conversations", conversation)
		if err != nil {
			return err
		}
		var conv map[string]any
		found, err := tx.Get(ref, &conv)
		if err != nil || !found {
			return err
		}
		_, seconds := k.Interval(l.sid)
		if l.result.SpeechSeconds != nil {
			seconds = formatSeconds(*l.result.SpeechSeconds)
		}
		transcript, err := transcriptDigest(u, conv)
		if err != nil {
			return err
		}
		status := []string{}
		if v := stringField(conv, "status"); v != "" {
			status = append(status, v)
		}
		edit = &batchcompare.Edit{Conversation: conversation, Op: "append_parts", Units: []string{l.sid}, Parts: ids,
			FieldsSet: slices.Sorted(maps.Keys(conv)), StatusValues: status, Transcript: transcript, SpeechS: seconds}
		return nil
	})
	if err == nil && assigned {
		k.Emit(u.OwnerID, "unit", l.sid, "projection_assign", "assigned", map[string]any{"part_ids": partIDs}, nil)
		shared := map[string]any{"part_ids": partIDs}
		if l.result.SpeechSeconds != nil {
			shared["measured_s"] = formatSeconds(*l.result.SpeechSeconds)
		}
		k.Emit(u.OwnerID, "unit", l.sid, "projection_part", "appended", shared, nil)
		if edit != nil {
			k.EmitEdit(u.OwnerID, l.sid, *edit)
		}
	}
	return err
}

func transcriptDigest(u batch.Upload, conv map[string]any) (string, error) {
	t, _ := conv["started_at"].(time.Time)
	offset := float64(t.UnixNano())/1e9 - u.Units[0].Position.CaptureAt
	raw, _ := conv["transcript_segments"].([]any)
	segments := make([]map[string]any, 0, len(raw))
	for _, v := range raw {
		seg, _ := v.(map[string]any)
		speaker := stringField(seg, "speaker")
		if speaker == "" {
			speaker = "SPEAKER_00"
		}
		user, _ := seg["is_user"].(bool)
		segments = append(segments, map[string]any{"text": stringField(seg, "text"), "speaker": speaker, "is_user": user,
			"start": formatSeconds(number(seg["start"]) + offset), "end": formatSeconds(number(seg["end"]) + offset)})
	}
	payload, err := batchcompare.CanonicalJSON(segments)
	if err != nil {
		return "", err
	}
	mac := hmac.New(sha256.New, batchcompare.OwnerDigestKey([]byte("omi-batch-replay-v1-synthetic"), u.OwnerID))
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
		k.Emit(u.OwnerID, "upload", u.ContentID, "status_view", status,
			map[string]any{"status": status, "poll_class": poll, "checkpoint": strconv.Itoa(index)}, issued)
		k.RecordEvidence(k.unsupported...)
	}
	return nil
}

func object(row map[string]any, key string) map[string]any {
	v, _ := row[key].(map[string]any)
	return v
}

func stringField(row map[string]any, key string) string {
	v, _ := row[key].(string)
	return v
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
