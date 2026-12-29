package speakerstore

import (
	"context"
	"errors"
	"path"
	"slices"
	"time"

	plans "github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type history struct {
	target      []float64
	competitors map[string][]float64
	ignored     map[string]map[int]bool
	recent      []fields
	jobs        map[string]bool
	people      map[string]fields
}

// VoiceMatches uses the read snapshot for eligibility and competing voices.
// Never fetch audio or compute embeddings on the request path.
func (s *Store) VoiceMatches(ctx context.Context, c apix.Call, id string) ([]api.Match, error) {
	uid := c.Tenant()
	now := s.Clock.Now().UTC()

	var person, user fields
	exists, err := s.docs.ReadGuarded(ctx, c, uid, "people", id, &person)
	if err != nil {
		return nil, err
	}
	if !exists || person["is_dismissed"] == true {
		return nil, api.ErrMissing
	}
	if _, ok := person["id"]; !ok {
		person["id"] = id
	}
	if person, err = s.matchJob(ctx, c, person); err != nil {
		return nil, err
	}
	mask := []string{"subscription", "subscription_promo", "stripe_renewal_state", "speaker_embedding", "speaker_auto_enroll_authority", "private_cloud_sync_enabled", "save_other_voice_profiles"}
	if _, err = s.docs.ReadTenantRoot(ctx, c, mask, &user); err != nil {
		return nil, err
	}
	sub, err := plans.ParseSubscription(user, false)
	if err != nil {
		return nil, err
	}
	plan, err := sub.ValidPlan(now, user["subscription_promo"])
	if err != nil || plan == "" || plan == plans.Basic {
		return nil, err
	}
	target, err := s.voiceprint(uid, person, user, now)
	if err != nil || len(target) == 0 {
		return nil, err
	}
	var h history
	err = s.docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		h = history{target: target, jobs: map[string]bool{}, people: map[string]fields{}}
		if e := s.history(tx, uid, user, now, id, &h); e != nil {
			return e
		}
		return s.finishLearning(tx, uid, now, h)
	})
	if err != nil {
		return nil, err
	}
	return s.rank(ctx, uid, h)
}

func (s *Store) rank(ctx context.Context, uid string, h history) ([]api.Match, error) {
	slices.SortStableFunc(h.recent, func(a, b fields) int { return timestamp(b["started_at"]).Compare(timestamp(a["started_at"])) })
	var out []api.Match
	for _, conversation := range h.recent {
		found, e := s.matchConversation(ctx, uid, conversation, h, 5-len(out))
		if e != nil {
			if errors.Is(e, context.DeadlineExceeded) {
				return out, e
			}
			return nil, e
		}
		out = append(out, found...)
		if len(out) >= 5 {
			break
		}
	}
	return out, nil
}

func (s *Store) competitors(tx *docstore.Tx, root docstore.Ref, uid string, user fields, now time.Time, h *history) error {
	scan := docstore.GroupScan{Collection: "people", FullDocument: true, Limit: 501}
	for {
		rows, err := tx.ScanChildren(root, scan)
		if err != nil {
			return err
		}
		for _, row := range rows {
			p := row.Fields
			h.people[path.Base(row.Path)] = p
			if p["is_dismissed"] == true {
				continue
			}
			if _, ok := p["id"]; !ok {
				p["id"] = path.Base(row.Path)
			}
			if e := h.noteJob(p); e != nil {
				return e
			}
			if v, vecErr := s.voiceprint(uid, p, user, now); vecErr == nil && v != nil {
				h.competitors[field[string](p, "id")] = v
			}
		}
		if len(rows) < scan.Limit {
			return nil
		}
		scan.AfterPath = rows[len(rows)-1].Path
	}
}

func (s *Store) recent(tx *docstore.Tx, root docstore.Ref, uid string, now time.Time, h *history) error {
	since := now.Add(-30 * 24 * time.Hour)
	scan := docstore.GroupScan{
		Collection: conversations, FullDocument: true, Limit: 25 + 64, DocumentIDDescending: true,
		Filters: []docstore.Filter{
			{Field: "discarded", Operator: "==", Value: false},
			{Field: "created_at", Operator: ">=", Value: since},
			{Field: "created_at", Operator: "<=", Value: now},
		},
		Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}},
	}
	// Refill after each page of hidden rows, including marker hits.
	for visible, skipped := 0, 0; visible < 25 && skipped < 64; {
		scan.Limit = min(25-visible, 64-skipped)
		rows, err := tx.ScanChildren(root, scan)
		if err != nil {
			return err
		}
		allowed, err := s.visibleMatches(tx, root, uid, now, rows)
		if err != nil {
			return err
		}
		skipped += len(rows) - len(allowed)
		visible += len(allowed)
		for _, m := range allowed {
			start := timestamp(m["started_at"])
			if anyTruthy(m, "deleted", "discarded", "is_locked") || m["status"] != "completed" || start.Before(since) || start.After(now) {
				continue
			}
			if _, ok := m["id"]; !ok {
				return api.ErrMissing
			}
			h.recent = append(h.recent, m)
		}
		if len(rows) < scan.Limit {
			break
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return err
		}
	}
	return s.decodeRecent(tx, uid, h.recent)
}

func (s *Store) decodeRecent(tx *docstore.Tx, uid string, recent []fields) error {
	for _, m := range recent {
		raw := m["transcript_segments"]
		if !truthy(raw) {
			m["transcript_segments"] = []any{}
			continue
		}
		switch raw.(type) {
		case []any, []byte, fields:
		case string:
			if m["data_protection_level"] != "enhanced" {
				return speakers.ErrInvalidState
			}
		default:
			return speakers.ErrInvalidState
		}
		segs, e := s.teachingSegments(tx, uid, field[string](m, "id"), m)
		if e != nil {
			return e
		}
		m["transcript_segments"] = segs
	}
	return nil
}

func (s *Store) history(tx *docstore.Tx, uid string, user fields, now time.Time, id string, h *history) error {
	root, err := docstore.Doc("users", uid)
	if err != nil {
		return err
	}
	h.competitors = map[string][]float64{}
	if v, e := storedVector(user["speaker_embedding"]); e == nil {
		h.competitors["user"] = v
	}
	if err = s.competitors(tx, root, uid, user, now, h); err != nil {
		return err
	}
	delete(h.competitors, id)
	stateRef, err := stateRef(uid)
	if err != nil {
		return err
	}
	var state fields
	if _, err = tx.Get(stateRef, &state); err != nil {
		return err
	}
	markers := fieldMap(state["ignored_voices"])
	if markers == nil && truthy(state["ignored_voices"]) {
		return speakers.ErrInvalidState
	}
	h.ignored = map[string]map[int]bool{}
	for _, m := range ignoredMarkers(markers) {
		if h.ignored[m.id] == nil {
			h.ignored[m.id] = map[int]bool{}
		}
		h.ignored[m.id][int(m.speaker)] = true
	}
	return s.recent(tx, root, uid, now, h)
}

func (s *Store) visibleMatches(tx *docstore.Tx, root docstore.Ref, uid string, now time.Time, rows []docstore.ScanRow) ([]fields, error) {
	var candidates []docstore.ScanRow
	for _, row := range rows {
		ok, err := s.Visible(row.Fields, now)
		if err != nil {
			return nil, err
		}
		if ok {
			candidates = append(candidates, row)
		}
	}
	return withoutDeleted(tx, root, uid, candidates)
}

func withoutDeleted(tx *docstore.Tx, root docstore.Ref, uid string, candidates []docstore.ScanRow) ([]fields, error) {
	var allowed []fields
	var refs []docstore.Ref
	byID := map[string]docstore.Ref{}
	for _, row := range candidates {
		if _, ok := row.Fields["id"].(string); !ok && truthy(row.Fields["id"]) {
			return nil, api.ErrMarkers
		}

		for _, id := range []string{path.Base(row.Path), field[string](row.Fields, "id")} {
			if _, found := byID[id]; id == "" || found {
				continue
			}
			ref, e := docstore.Doc("users", uid, "deleted_conversations", id)
			if e != nil {
				return nil, api.ErrMarkers
			}
			byID[id] = ref
			refs = append(refs, ref)
		}
	}
	if len(refs) == 0 {
		return allowed, nil
	}
	gone, err := tx.ExistingChildren(root, "deleted_conversations", refs)
	if err != nil {
		return nil, api.ErrMarkers
	}
	for _, row := range candidates {
		m := row.Fields
		id := field[string](m, "id")
		_, removed := gone[byID[path.Base(row.Path)]]
		_, aliasRemoved := gone[byID[id]]
		if removed || aliasRemoved {
			continue
		}
		allowed = append(allowed, m)
	}
	return allowed, nil
}
