package telemetrystore

import (
	"context"
	"errors"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	// scanPage is one page of a bounded scan and scanPages how many are read: an
	// announcements collection past 2,000 matching documents is cut off, not unbounded.
	scanPage  = 500
	scanPages = 4
)

// announcementFields are the fields of the Announcement model: everything a list returns.
func announcementFields() []string {
	return []string{
		"id", "type", "created_at", "active", "app_version", "firmware_version", "device_models", "expires_at",
		"targeting", "display", "content",
	}
}

func equal(field string, value any) docstore.Filter {
	return docstore.Filter{Field: field, Operator: "==", Value: value}
}

// scan returns the announcements matching every filter, in document-id order, which is the
// order Python's unordered equality queries stream in.
func (s *Store) scan(ctx context.Context, filters ...docstore.Filter) ([]rules.Announcement, error) {
	rows, err := s.rows(ctx, filters...)
	if err != nil {
		return nil, err
	}
	var out []rules.Announcement
	for _, found := range rows {
		if item, ok := rules.AnnouncementFromDoc(found.Fields, lastSegment(found.Path)); ok {
			out = append(out, item)
		}
	}
	return out, nil
}

// rows pages through the announcement documents matching every filter.
func (s *Store) rows(ctx context.Context, filters ...docstore.Filter) ([]docstore.ScanRow, error) {
	var out []docstore.ScanRow
	after := ""
	for range scanPages {
		page, err := s.collection(ctx, docstore.GroupScan{
			Collection: announcements, Filters: filters, Fields: announcementFields(), AfterPath: after, Limit: scanPage,
		})
		if err != nil {
			return nil, fault(err)
		}
		out = append(out, page...)
		if len(page) < scanPage {
			break
		}
		after = page[len(page)-1].Path
	}
	return out, nil
}

// Changelogs are the active changelogs.
func (s *Store) Changelogs(ctx context.Context, _ apix.Call) ([]rules.Announcement, error) {
	return s.scan(ctx, equal("type", rules.AnnouncementChangelog), equal("active", true))
}

// Features are the active features of one app or firmware version.
func (s *Store) Features(ctx context.Context, _ apix.Call, versionField, version string) ([]rules.Announcement, error) {
	return s.scan(ctx, equal("type", rules.AnnouncementFeature), equal("active", true), equal(versionField, version))
}

// General are the active general announcements.
func (s *Store) General(ctx context.Context, _ apix.Call) ([]rules.Announcement, error) {
	return s.scan(ctx, equal("type", rules.AnnouncementGeneral), equal("active", true))
}

// Pending reads the tenant's dismissed ids in a fenced read-only transaction, then every
// active announcement.
func (s *Store) Pending(ctx context.Context, call apix.Call) ([]rules.Announcement, map[string]bool, error) {
	owner := call.Tenant()
	dismissed := map[string]bool{}
	err := s.fencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		clear(dismissed)
		parent, err := docstore.Doc(users, owner)
		if err != nil {
			return err
		}
		after := ""
		for range scanPages {
			rows, err := tx.ScanChildren(parent, docstore.GroupScan{
				Collection: dismissals, Fields: []string{"cta_clicked"}, AfterPath: after, Limit: scanPage,
			})
			if err != nil {
				return err
			}
			for _, row := range rows {
				dismissed[lastSegment(row.Path)] = true
			}
			if len(rows) < scanPage {
				break
			}
			after = rows[len(rows)-1].Path
		}
		return nil
	})
	if err != nil {
		return nil, nil, fault(err)
	}
	active, err := s.scan(ctx, equal("active", true))
	return active, dismissed, err
}

// storedDismissal is one users/{uid}/dismissed_announcements document.
type storedDismissal struct {
	DismissedAt time.Time `firestore:"dismissed_at"`
	CTAClicked  bool      `firestore:"cta_clicked"`
}

// Dismiss records the tenant's dismissal inside the fence. Unless allowMissing, the
// announcement is read in the same transaction and must exist.
func (s *Store) Dismiss(ctx context.Context, call apix.Call, id string, ctaClicked, allowMissing bool, now time.Time) (bool, error) {
	owner := call.Tenant()
	found := false
	err := s.fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		found = allowMissing
		if !allowMissing {
			announcement, _, err := get(tx, announcements, id)
			if err != nil {
				return err
			}
			found = announcement != nil
		}
		if !found {
			return nil
		}
		ref, err := docstore.Doc(users, owner, dismissals, id)
		if err != nil {
			return err
		}
		return tx.Set(ref, storedDismissal{DismissedAt: now.UTC(), CTAClicked: ctaClicked})
	})
	if err != nil {
		return false, fault(err)
	}
	return found, nil
}

// List returns announcements for the admin view, optionally of one type and only active.
func (s *Store) List(ctx context.Context, _ apix.Call, kind string, activeOnly bool) ([]rules.Announcement, error) {
	var filters []docstore.Filter
	if kind != "" {
		filters = append(filters, equal("type", kind))
	}
	if activeOnly {
		filters = append(filters, equal("active", true))
	}
	return s.scan(ctx, filters...)
}

// Get reads one announcement by its document id.
func (s *Store) Get(ctx context.Context, _ apix.Call, id string) (rules.Announcement, bool, error) {
	doc, found, err := s.global(ctx, announcements, id)
	if err != nil || !found {
		return rules.Announcement{}, false, fault(err)
	}
	item, ok := rules.AnnouncementFromDoc(doc, id)
	return item, ok, nil
}

// Create only commits if the announcement ID is unused.
func (s *Store) Create(ctx context.Context, _ apix.Call, announcement rules.Announcement) error {
	ref, err := docstore.Doc(announcements, announcement.ID)
	if err != nil {
		return fault(err)
	}
	fields := storable(rules.AnnouncementStored(announcement))
	err = s.globalWrite(ctx, func(tx *docstore.GlobalTx) error {
		return tx.Create(ref, fields)
	})
	if errors.Is(err, docstore.ErrExists) {
		return telemetry.ErrExists
	}
	return fault(err)
}

// Update applies the requested fields and returns the resulting announcement.
func (s *Store) Update(ctx context.Context, _ apix.Call, id string, fields map[string]any) (rules.Announcement, bool, error) {
	ref, refErr := docstore.Doc(announcements, id)
	if refErr != nil {
		return rules.Announcement{}, false, fault(refErr)
	}
	update := as[map[string]any](storable(fields))
	var result rules.Announcement
	var found bool
	err := s.globalWrite(ctx, func(tx *docstore.GlobalTx) error {
		fieldsBefore := map[string]any{}
		exists, err := tx.Get(ref, &fieldsBefore)
		found = exists
		if err != nil || !found {
			return err
		}
		maps.Copy(fieldsBefore, update)
		result, found = rules.AnnouncementFromDoc(fieldsBefore, id)
		return tx.Update(ref, update)
	})
	return result, found, fault(err)
}

// Delete deactivates or removes an existing announcement.
func (s *Store) Delete(ctx context.Context, _ apix.Call, id string, soft bool) (bool, error) {
	ref, refErr := docstore.Doc(announcements, id)
	if refErr != nil {
		return false, fault(refErr)
	}
	var found bool
	err := s.globalWrite(ctx, func(tx *docstore.GlobalTx) error {
		var fields map[string]any
		exists, err := tx.Get(ref, &fields)
		found = exists
		if err != nil || !found {
			return err
		}
		if soft {
			return tx.Update(ref, map[string]any{"active": false})
		}
		return tx.Delete(ref)
	})
	return found, fault(err)
}
