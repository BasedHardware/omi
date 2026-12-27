package convwritestore

import (
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Edit commits the checked source revision and Home receipts together. The
// starred response uses that revision and Firestore's commit time, so it needs
// no second read of the row, markers, entitlement, or photo collection.
func (s *Polls) Edit(ctx context.Context, c apix.Call, e convwrite.Edit) (json.RawMessage, error) {
	var before record
	var committed time.Time
	var err error
	for attempt := 1; ; attempt++ {
		before, err = s.load(ctx, c, e, e.Visibility == "" && !e.Unlink)
		if err != nil {
			return nil, err
		}
		committed, err = s.commitEdit(ctx, c, e, before)
		if !retryConflict(err, attempt) {
			break
		}
	}
	if err != nil {
		return nil, err
	}
	if e.Visibility != "" {
		return nil, (Redis{Client: s.Redis}).Visibility(ctx, c, e.ID, e.Visibility != "private")
	}
	if e.Unlink {
		s.invalidate(ctx, c.Tenant())
		return nil, nil
	}
	if e.Title != nil {
		s.syncIndex(ctx, c, e.ID)
	}
	before.data["updated_at"] = committed
	if s.Repeats {
		asServed(before.data)
	}
	return s.Render(before.data, s.Clock.Now(), e.Title == nil)
}

// Restart from the guarded read only when Firestore rejected the commit.
func retryConflict(err error, attempt int) bool {
	var failure *docstore.CallError
	return attempt < 3 && errors.As(err, &failure) && failure.Code == "FailedPrecondition"
}

func (s *Polls) commitEdit(ctx context.Context, c apix.Call, e convwrite.Edit, before record) (time.Time, error) {
	uid := c.Tenant()
	fields := row{}
	switch {
	case e.Starred != nil:
		fields["starred"] = *e.Starred
	case e.Title != nil:
		fields = row{"structured.title": *e.Title, "user_title": *e.Title, "summary_due_at": nil}
	case e.Visibility != "":
		fields = row{"visibility": e.Visibility, "owner_uid": uid}
		if e.Visibility == "private" {
			fields["owner_uid"] = docstore.DeleteField
		}
	case e.Unlink:
		fields = row{"calendar_event": nil}
		if v, ok := before.data["calendar_event"]; ok && v == nil {
			return time.Time{}, nil
		}
	}
	return s.Docs.FencedCommitTime(ctx, c, uid, func(tx *docstore.Tx) error {
		return s.update(tx, uid, e.ID, fields, before, e.Unlink)
	})
}

func (s *Polls) load(ctx context.Context, c apix.Call, e convwrite.Edit, render bool) (record, error) {
	for attempt := 1; ; attempt++ {
		rec, err := s.checked(ctx, c, e, render)
		if err != nil || !truthy(rec.data["is_locked"]) {
			return rec, err
		}
		rec.version, err = s.unlock(ctx, c, e.ID, rec)
		if retryConflict(err, attempt) {
			continue
		}
		if err != nil {
			return record{}, convwrite.ErrRecovery
		}
		rec.data["is_locked"] = false
		return rec, nil
	}
}

func (s *Polls) checked(ctx context.Context, c apix.Call, e convwrite.Edit, render bool) (record, error) {
	uid, now := c.Tenant(), s.Clock.Now()
	var rec record
	var raw string
	var on bool
	if e.Visibility != "private" && !s.Reviewers[uid] && s.History != nil {
		raw, on = s.History(ctx, c)
	}
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		version, data, err := s.ReadEdit(tx, uid, e, render)
		if err != nil {
			return err
		}
		if err = s.check(tx, uid, e.ID, data, now); err != nil {
			return err
		}
		if on && s.Hidden(tx, e, raw, data, now) {
			return convwrite.ErrHistory
		}
		rec = record{data: data, version: version}
		return nil
	})
	return rec, err
}

// Recovery precedes the requested action. Its own commit includes both deletion
// authorities and the Home invalidation. Redis signals are best effort.
func (s *Polls) unlock(ctx context.Context, c apix.Call, id string, rec record) (time.Time, error) {
	uid := c.Tenant()
	if rec.data["id"] != id {
		return time.Time{}, convwrite.ErrRecovery
	}
	patch := row{"is_locked": false}
	version, err := s.Docs.FencedCommitTime(ctx, c, uid, func(tx *docstore.Tx) error {
		gate, err := docstore.Doc("legal_hold_deletion_gates", uid)
		if err != nil {
			return err
		}
		var fields row
		found, err := tx.Get(gate, &fields)
		if err != nil || found && !clearGate(fields, s.Clock.Now()) {
			return convwrite.ErrRecovery
		}
		return s.update(tx, uid, id, patch, rec, true)
	})
	if err != nil {
		return time.Time{}, err
	}
	rec.data["home_source_version"] = patch["home_source_version"]
	s.invalidate(ctx, uid)
	s.signal(ctx, "credits_invalidated:"+uid, "1", "120")
	return version, nil
}

func clearGate(g row, now time.Time) bool {
	started, ok := g["started_at"].(time.Time)
	if !ok || g["schema_version"] != "legal_hold_deletion_gate.v1" {
		return false
	}
	for _, key := range []string{"uid", "kind", "token"} {
		if strings.TrimSpace(str(g[key])) == "" {
			return false
		}
	}
	expires, bounded := g["expires_at"].(time.Time)
	if !bounded && g["expires_at"] != nil {
		return false
	}
	switch g["state"] {
	case "completed", "failed":
		return true
	case "running":
		return g["kind"] == "external_data_write" || !truthy(g["remote_inflight"]) && (bounded && !now.Before(expires) || now.Sub(started) >= 6*time.Hour)
	default:
		return false
	}
}

func (s *Polls) invalidate(ctx context.Context, uid string) {
	s.signal(ctx, "people_stats:v1:"+uid+":generation", token(), "86400")
}

func (s *Polls) check(tx docstore.TenantReadTx, uid, id string, data row, now time.Time) error {
	if truthy(data["deleted"]) || truthy(data["recording"]) {
		return convwrite.ErrMissing
	}
	if err := checkMarker(tx, id); err != nil {
		return err
	}
	ok, err := s.Allowed(tx, uid, data)
	if err != nil {
		return convwrite.ErrMarkers
	}
	if !ok {
		return convwrite.ErrMissing
	}
	if truthy(data["is_locked"]) {
		if truthy(data["processing_deferred"]) || uid == "omi-release-probe" || s.Reviewers[uid] {
			return convwrite.ErrLocked
		}
		var user row
		if _, err = tx.Get(nil, &user); err != nil {
			return convwrite.ErrRecovery
		}
		return s.checkRecovery(user, now)
	}
	return nil
}

// PaidLockRecovery.eligible disables the own-key bypass. Only an unlimited
// plan can be resolved without reading usage.
func (s *Polls) checkRecovery(user row, now time.Time) error {
	sub, err := rules.EffectiveSubscription(user, now, false)
	if err != nil {
		return convwrite.ErrRecovery
	}
	if !sub.Active {
		return convwrite.ErrLocked
	}
	plan, err := sub.ValidPlan(now, nil)
	if err != nil {
		return convwrite.ErrRecovery
	}
	if plan == "" || plan == rules.Basic {
		return convwrite.ErrLocked
	}
	if !rules.UnlimitedTranscription(plan) {
		if s.RefusePaidLock != nil {
			s.RefusePaidLock()
		}
		return convwrite.ErrRecovery
	}
	return nil
}

func (s *Polls) signal(ctx context.Context, key, value, ttl string) {
	if _, err := s.Redis.Do(ctx, "SET", key, value, "EX", ttl); err != nil {
		slog.WarnContext(ctx, "conversation cache invalidation deferred")
	}
}

func token() string { return strings.ReplaceAll(uuid.NewString(), "-", "") }

// update_conversation may skip a receipt which is already dirty. Direct
// reference updates (starred and visibility) always write both receipts.
func (s *Polls) update(tx *docstore.Tx, uid, id string, fields row, rec record, allowDirtySkip bool) error {
	fields["home_list_transcript"] = docstore.DeleteField
	fields["home_list_transcript_source_version"] = docstore.DeleteField
	version := str(rec.data["home_source_version"])
	parsed, err := uuid.Parse(version)
	if !allowDirtySkip || !s.SkipDirty || id == "home_feed_control" || err != nil || parsed.Version() != 4 || parsed.Variant() != uuid.RFC4122 || strings.ReplaceAll(parsed.String(), "-", "") != version || rec.data["home_prepared_source_version"] == version {
		return s.StageEdit(tx, uid, id, fields, rec.version)
	}
	source, err := ref(uid, id)
	if err != nil {
		return err
	}
	control, err := docstore.Doc("users", uid, "episode_links", "home_feed_control")
	if err != nil {
		return err
	}
	fields["home_source_version"] = token()
	if err = tx.UpdateAtVersion(source, fields, rec.version); err != nil {
		return err
	}
	return tx.Merge(control, row{"ready": false, "generation": token()})
}

func checkMarker(tx docstore.TenantReadTx, id string) error {
	var marker row
	gone, err := tx.Get([]string{"deleted_conversations", id}, &marker)
	if err != nil {
		return convwrite.ErrMarkers
	}
	if gone {
		return convwrite.ErrMissing
	}
	return nil
}
