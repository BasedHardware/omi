package sessionstore

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// ConfigureCaptureFence shares a control between the outer upload check and
// the commit checks. Only the reserved control document is globally readable.
func (s *Store) ConfigureCaptureFence(now clock.Clock, docs *docstore.Store, registry *prometheus.Registry, strict bool) pg.CaptureFence {
	s.captureDocs = docs
	ref, refErr := docstore.Doc("rollout_cohorts", "_ramp_capture_deletion_fence")
	var mu sync.Mutex
	var until time.Time
	var mode, cached string
	counter := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_capture_deletion_wait_total", Help: "Ambiguous capture decisions, including retries."}, []string{"stage", "mode"})
	failures := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_capture_deletion_control_failures_total", Help: "Failed capture guard control refreshes."}, []string{"phase", "mode"})
	if registry != nil {
		registry.MustRegister(counter, failures)
	}
	s.CaptureFence = pg.CaptureFence{
		Mode: func(ctx context.Context) string {
			mu.Lock()
			defer mu.Unlock()
			if now.Now().Before(until) {
				return cached
			}
			read, cancel := context.WithTimeout(ctx, time.Second)
			defer cancel()
			var doc map[string]any
			found, err := false, refErr
			if err == nil {
				found, err = docs.ReadGlobal(read, ref, &doc)
			}
			next, ok := doc["mode"].(string)
			switch {
			case err == nil && !found && !strict:
				mode = "off"
			case err == nil && found && ok && doc["schema_version"] == int64(1) && (next == "shadow" || next == "on" || next == "off"):
				mode = next
			default:
				phase := "warm"
				if mode == "" {
					phase = "cold"
				}
				cached = mode
				if cached == "" {
					cached = "off"
					if strict {
						cached = "unknown"
					}
				}
				failures.WithLabelValues(phase, cached).Inc()
				until = now.Now().Add(2 * time.Second)
				return cached
			}
			cached = mode
			until = now.Now().Add(30 * time.Second)
			return mode
		},
		Observe: func(stage, mode string) { counter.WithLabelValues(stage, mode).Inc() },
	}
	return s.CaptureFence
}

// A purge may already have replaced the source session. Check both in
// one snapshot, including notices whose range has not been filled in yet.
// Closed sessions have a trimmed range in the purge log (see closedEdge).
const captureOverlapSQL = `WITH spans AS (SELECT $3::double precision AS lo,$4::double precision AS hi),` + captureCandidates

const receiptOverlapSQL = `WITH spans AS MATERIALIZED (
 SELECT capture_start_s AS lo,capture_end_s AS hi FROM session_chunks
 WHERE uid=$1 AND upload_ids @> ARRAY[$3::text]),` + captureCandidates

const captureCandidates = ` candidates AS (
 SELECT s.deleted_at IS NOT NULL OR p.uid IS NOT NULL AS blocked, candidate.id AS source
 FROM sessions s CROSS JOIN LATERAL (
 SELECT DISTINCT id FROM unnest(ARRAY[s.conversation_id,NULLIF(s.target_conversation_id,''),s.session_id]) id WHERE id IS NOT NULL
 ) candidate LEFT JOIN session_privacy_purges p ON p.uid=s.uid AND p.conversation_id=candidate.id
 WHERE s.uid=$1 AND s.session_id<>$2 AND EXISTS (SELECT FROM spans WHERE s.capture_start_s<hi AND s.capture_end_s>lo)
 UNION ALL
 SELECT true,p.conversation_id FROM session_privacy_purges p
 WHERE p.uid=$1 AND p.conversation_id<>'' AND EXISTS (SELECT FROM spans WHERE p.capture_start_s<hi+` + pg.CapturePadding + `
 AND p.capture_end_s>lo-` + pg.CapturePadding + `)
 LIMIT 9)
 SELECT COALESCE(bool_or(blocked),false),array_agg(source) FROM candidates`

// checkCapture runs inside admission or the SQL transaction holding the
// publication revision. Check live neighbours too: the Firestore marker can
// commit before the corresponding SQL notice arrives.
func (s *Store) checkCapture(ctx context.Context, tx pgx.Tx, a queue.Admitting, row *session.Session, stage string) error {
	if row.Kind != session.ExternalUpload {
		return nil
	}
	mode := s.CaptureFence.Current(ctx)
	if mode == "off" {
		return nil
	}
	wait := func() error {
		if mode == "on" && stage != "admit" {
			return session.ErrCapturePending
		}
		if s.CaptureFence.Blocks(stage, mode) {
			return session.ErrCapturePending
		}
		return nil
	}
	if mode == "unknown" {
		return wait()
	}
	if stage != "admit" && mode == "on" {
		var locked bool
		if err := tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", row.UID).Scan(&locked); err != nil {
			return err
		}
		if !locked {
			return wait()
		}
	}
	ids, err := captureSources(ctx, tx, row, stage)
	if errors.Is(err, session.ErrCapturePending) {
		return wait()
	}
	if err != nil {
		return err
	}
	if len(ids) == 0 {
		return nil
	}
	if stage != "admit" && mode == "on" {
		row.CaptureSources = ids
		return nil
	}
	if readErr := s.checkSourceMarkers(ctx, a, ids); readErr != nil {
		return wait()
	}
	return nil
}

func captureSources(ctx context.Context, tx pgx.Tx, row *session.Session, stage string) ([]string, error) {
	var blocked bool
	var ids []string
	if err := tx.QueryRow(ctx, captureOverlapSQL, row.UID, row.ID, row.CaptureStart, row.CaptureEnd).Scan(&blocked, &ids); err != nil {
		return nil, err
	}
	if blocked || len(ids) > 8 {
		return nil, session.ErrCapturePending
	}
	if target := row.Metadata.ConversationID; target != "" && !row.Metadata.UntrustedCapture && !slices.Contains(ids, target) {
		ids = append(ids, target)
	}
	if stage == "flush" {
		for _, id := range []string{row.ConversationID, row.ID} {
			if id != "" && !slices.Contains(ids, id) {
				ids = append(ids, id)
			}
		}
	}
	return ids, nil
}

func (s *Store) checkSourceMarkers(ctx context.Context, a queue.Admitting, ids []string) error {
	uid := a.Tenant()
	return s.captureDocs.Fenced(ctx, a, uid, func(r *docstore.Tx) error {
		for _, id := range ids {
			gone, err := r.CaptureDeleted(uid, id)
			if err != nil {
				return err
			}
			if gone {
				return session.ErrCapturePending
			}
		}
		return nil
	})
}

func (s *Store) noteCaptureWait(ctx context.Context, row session.Session, result *error) {
	if errors.Is(*result, session.ErrCapturePending) {
		if s.CaptureFence.Observe != nil {
			s.CaptureFence.Observe("publish", "on")
		}
		_, markErr := s.pool.Exec(ctx, `UPDATE sessions SET capture_wait_revision=$3
 WHERE uid=$1 AND session_id=$2 AND deleted_at IS NULL AND revision=$3
 AND (revision>flushed OR conversation_id IS NULL) AND capture_wait_revision IS DISTINCT FROM $3`, row.UID, row.ID, row.Revision)
		if markErr != nil {
			*result = markErr
		}
	}
}

func (s *Store) checkReplay(ctx context.Context, tx pgx.Tx, a queue.Admitting, c session.Chunk, kind session.Kind, exists bool) error {
	if (exists || c.State == session.Silent) && kind == session.ExternalUpload && s.CaptureFence.Current(ctx) != "off" {
		var meta session.Metadata
		if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
			return session.ErrBindMetadata
		}
		row := session.Session{UID: c.UID, Kind: kind, CaptureStart: c.CaptureStart, CaptureEnd: c.CaptureEnd, Metadata: meta}
		if guardErr := s.checkCapture(ctx, tx, a, &row, "admit"); guardErr != nil {
			return guardErr
		}
	}
	return nil
}

// CheckReceipt guards only replay and WAL receipt lookup. A matching handle
// skips admission, and a deletion may still be in transit to Postgres.
func (s *Store) CheckReceipt(ctx context.Context, a queue.Admitting, handle string) error {
	mode := s.CaptureFence.Current(ctx)
	if mode == "off" {
		return nil
	}
	if err := a.Err(); err != nil {
		return err
	}
	var ids []string
	var blocked bool
	err := s.pool.QueryRow(ctx, receiptOverlapSQL, a.Tenant(), "", handle).Scan(&blocked, &ids)
	if mode != "unknown" && err == nil && !blocked && len(ids) <= 8 &&
		(len(ids) == 0 || s.checkSourceMarkers(ctx, a, ids) == nil) {
		return nil
	}
	if s.CaptureFence.Blocks("receipt", mode) {
		return session.ErrCapturePending
	}
	return nil
}
