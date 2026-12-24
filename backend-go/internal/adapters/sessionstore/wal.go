package sessionstore

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"math"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

// PlanWAL runs with the upload subject and shared privacy lock held. An exact
// retry must follow its saved manifest even if the switch or retention changed.
func (s *Store) PlanWAL(ctx context.Context, a queue.Admitting, objects session.ObjectStore, handle string, input []session.Audio, d session.UploadDetails) (session.WALPlan, error) {
	if err := a.Err(); err != nil {
		return session.WALPlan{}, err
	}
	var keys []session.IdempotencyKey
	var committed, cancelled bool
	var storedHandle string
	err := s.pool.QueryRow(ctx, `SELECT handle,keys,committed,cancelled FROM session_external_receipts
 WHERE uid=$1 AND content_id=$2 AND epoch=$3`, a.Tenant(), d.ContentID, d.EngineEpoch).Scan(&storedHandle, &keys, &committed, &cancelled)
	if err == nil {
		if storedHandle != handle {
			return session.WALPlan{}, ErrReceiptConflict
		}
		if cancelled {
			return session.WALPlan{}, session.ErrDeleted
		}
		if !committed || session.UploadHandle(keys) == handle {
			return session.WALPlan{}, nil
		}
		return s.replayWAL(ctx, a, keys)
	}
	if !errors.Is(err, pgx.ErrNoRows) {
		return session.WALPlan{}, err
	}
	if d.SkipWALOverlap || objects == nil || s.NativeDocs == nil {
		return session.WALPlan{}, nil
	}
	// A slow or unavailable proof source must not exhaust the admission deadline.
	proof, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	var plan session.WALPlan
	for _, in := range input {
		if !s.trimUnit(proof, a, objects, in, &plan) || len(plan.Remaining)+len(plan.Prior) > 128 {
			return session.WALPlan{}, nil
		}
	}
	if len(plan.Prior) > 0 && !s.liveWAL(proof, a, plan.Prior) {
		return session.WALPlan{}, nil
	}
	return plan, nil
}

func (s *Store) replayWAL(ctx context.Context, a queue.Admitting, keys []session.IdempotencyKey) (session.WALPlan, error) {
	var plan session.WALPlan
	for _, key := range keys {
		c, err := s.Lookup(ctx, a, key)
		if err != nil {
			return session.WALPlan{}, err
		}
		plan.Prior = append(plan.Prior, session.WALWitness{Chunk: c})
	}
	return plan, nil
}

func phoneWAL(m session.Metadata) bool {
	return (m.ClientPlatform == "ios" || m.ClientPlatform == "android") && m.ClientDeviceID != "" && m.Source != "" &&
		!m.UntrustedCapture && m.ConversationID == "" && m.JournalGeneration == nil && m.HoldContent == ""
}

func sameWAL(m, other session.Metadata) bool {
	return phoneWAL(other) && other.ClientDeviceID == m.ClientDeviceID && other.Source == m.Source && other.Locked == m.Locked &&
		other.PrivacyGeneration == m.PrivacyGeneration && other.EngineEpoch == m.EngineEpoch
}

const usableWAL = `c.kind='external_upload' AND s.kind='external_upload' AND s.deleted_at IS NULL AND s.empty_at IS NULL
 AND s.conversation_id IS NOT NULL AND s.conversation_id<>'' AND s.target_conversation_id='' AND s.journal_generation IS NULL
 AND c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL
 AND NOT c.metadata ?| ARRAY['journal_content','hold_content','phone_retry_blocked']
 AND (c.state IN ('pending','reserved') OR (c.state='complete' AND c.result IS NOT NULL AND c.result_revision>0))`

func (s *Store) walCandidates(ctx context.Context, a queue.Admitting, in session.Audio) ([]session.WALWitness, error) {
	rows, err := s.pool.Query(ctx, `SELECT `+chunkColumns+`,s.conversation_id FROM sessions s
 JOIN session_chunks c ON c.uid=s.uid AND c.session_id=s.session_id
 WHERE s.uid=$1 AND s.capture_start_s<$3 AND s.capture_end_s>$2
 AND c.capture_start_s<$3 AND c.capture_end_s>$2 AND `+usableWAL+`
 ORDER BY c.capture_start_s,c.chunk_key LIMIT 16`, a.Tenant(), in.CaptureStart-1, in.CaptureStart+in.Duration+1)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(row pgx.CollectableRow) (session.WALWitness, error) {
		var w session.WALWitness
		return w, row.Scan(append(chunkFields(&w.Chunk), &w.Conversation)...)
	})
}

func (s *Store) trimUnit(ctx context.Context, a queue.Admitting, objects session.ObjectStore, in session.Audio, plan *session.WALPlan) bool {
	var m session.Metadata
	pcm := session.WALPCM(in.Bytes)
	if in.Silent || pcm == nil || json.Unmarshal(in.Metadata, &m) != nil || !phoneWAL(m) {
		plan.Remaining = append(plan.Remaining, in)
		return true
	}
	candidates, err := s.walCandidates(ctx, a, in)
	if err != nil {
		return false
	}
	var matches []rules.WALRange
	for _, w := range candidates {
		var other session.Metadata
		c := w.Chunk
		if json.Unmarshal(c.Metadata, &other) != nil || !sameWAL(m, other) {
			continue
		}
		raw, openErr := objects.Open(ctx, a, c.Key, c.Object)
		if openErr != nil || session.Key(a.Tenant(), c.CaptureStart, sha256.Sum256(raw)) != c.Key {
			continue
		}
		shared := rules.SharedWAL(pcm, session.WALPCM(raw), int(math.Round((c.CaptureStart-in.CaptureStart)*rules.WALRate)))
		if len(shared) == 0 {
			continue
		}
		matches = append(matches, shared...)
		if !slices.ContainsFunc(plan.Prior, func(row session.WALWitness) bool { return row.Chunk.Key == c.Key }) {
			plan.Prior = append(plan.Prior, w)
		}
	}
	if len(matches) == 0 {
		plan.Remaining = append(plan.Remaining, in)
		return true
	}
	count := len(pcm) / 2
	for _, span := range rules.UncoveredWAL(count, matches) {
		part, sliceErr := session.SliceWAL(in, m, span)
		if sliceErr != nil {
			return false
		}
		plan.Remaining = append(plan.Remaining, part)
		count -= span.End - span.Start
	}
	plan.Samples += count
	return true
}

func (s *Store) liveWAL(ctx context.Context, a queue.Admitting, proofs []session.WALWitness) bool {
	return s.NativeDocs.ReadTenant(ctx, a, func(read docstore.TenantReadTx) error {
		seen := make(map[string]bool)
		for _, w := range proofs {
			if seen[w.Chunk.SessionID] {
				continue
			}
			var doc map[string]any
			found, err := read.Get([]string{"conversations", w.Conversation}, &doc)
			if err != nil {
				return err
			}
			if !found || session.Truthy(doc["deleted"]) || doc["sync_batch_session_id"] != w.Chunk.SessionID {
				return session.ErrDeleted
			}
			seen[w.Chunk.SessionID] = true
		}
		return nil
	}) == nil
}

// Refuse stale proof before registering any receipt. A retry will use the
// original audio if the prior generation or session has gone away.
func lockWAL(ctx context.Context, tx pgx.Tx, uid string, proofs []session.WALWitness) error {
	for _, w := range proofs {
		c := w.Chunk
		var ok bool
		err := tx.QueryRow(ctx, `SELECT true FROM session_chunks c JOIN sessions s USING(uid,session_id)
 WHERE c.uid=$1 AND c.chunk_key=$2 AND c.session_id=$3 AND s.conversation_id=$4
 AND c.object_uri=$5 AND c.object_generation=$6 AND `+usableWAL+` FOR UPDATE OF c,s`,
			uid, c.Key, c.SessionID, w.Conversation, c.Object.URI, c.Object.Generation).Scan(&ok)
		if errors.Is(err, pgx.ErrNoRows) {
			return queue.ErrState
		}
		if err != nil {
			return err
		}
	}
	return nil
}
