package appsstore

import (
	"context"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// markerStatusField is the deletion marker's state field (docstore's fence reads the same).
const markerStatusField = "wipe_status"

// markersKept bounds the marker memory; above it, expired entries are dropped.
const markersKept = 20000

// marker is one creator's remembered deletion state.
type marker struct {
	blocked bool
	readAt  time.Time
}

// CurrentDeleting bypasses the process cache for live catalog projections.
func (s *Store) CurrentDeleting(ctx context.Context, call apix.Call, uids []string) (map[string]bool, error) {
	return s.deleting(ctx, call, uids, true)
}

// Deleting reports, per creator, whether the account-deletion marker blocks access. A
// marker is remembered for MarkerTTL. One that cannot be read is reported as blocking for
// this call and not remembered: absence of an answer is never read as "not deleting".
func (s *Store) Deleting(ctx context.Context, call apix.Call, uids []string) (map[string]bool, error) {
	return s.deleting(ctx, call, uids, false)
}

func (s *Store) deleting(ctx context.Context, call apix.Call, uids []string, fresh bool) (map[string]bool, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	now := s.clock.Now()
	blocked := make(map[string]bool, len(uids))
	var unknown []string
	s.markersMu.Lock()
	for _, uid := range uids {
		if known, held := s.markers[uid]; !fresh && held && now.Sub(known.readAt) < MarkerTTL {
			blocked[uid] = known.blocked
		} else {
			unknown = append(unknown, uid)
		}
	}
	s.markersMu.Unlock()
	read := make(map[string]marker, len(unknown))
	var valid []string
	for _, uid := range unknown {
		if !docstore.StorableID(uid) {
			blocked[uid] = true
			continue
		}
		valid = append(valid, uid)
	}
	for start := 0; start < len(valid); start += 100 {
		chunk := valid[start:min(start+100, len(valid))]
		markers, err := s.docs.ReadDeletionMarkers(ctx, chunk)
		if err != nil {
			if ctxErr := ctx.Err(); ctxErr != nil {
				return nil, ctxErr
			}
			for _, uid := range chunk {
				blocked[uid] = true
			}
			continue
		}
		for _, uid := range chunk {
			fields := markers[uid]
			blocked[uid] = docstore.Blocks(fields != nil, fields[markerStatusField])
			read[uid] = marker{blocked: blocked[uid], readAt: now}
		}
	}
	s.remember(read, now)
	return blocked, nil
}

func (s *Store) remember(read map[string]marker, now time.Time) {
	s.markersMu.Lock()
	defer s.markersMu.Unlock()
	if len(s.markers)+len(read) > markersKept {
		for uid, known := range s.markers {
			if now.Sub(known.readAt) >= MarkerTTL {
				delete(s.markers, uid)
			}
		}
	}
	maps.Copy(s.markers, read)
}
