package integrationsstore

import (
	"context"
	"net/http"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

func (s *Store) status(ctx context.Context, call apix.Call, key string) (integrations.Status, error) {
	out := integrations.Status{AppKey: key}
	if !integrations.DocumentID(key) {
		return out, responseError(http.StatusNotFound, apix.ReasonInvalidRequest, "Integration not found")
	}
	err := s.readTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		grantKey := key
		if key == integrations.GoogleMail {
			grantKey = integrations.GoogleCalendar
		}
		var flags struct {
			Connected     any `firestore:"connected"`
			GrantedScopes any `firestore:"granted_scopes"`
		}
		if err := grant(tx, grantKey, &flags); err != nil {
			return err
		}
		out.Connected = pyvalue.Truthy(flags.Connected)
		switch key {
		case integrations.GoogleMail:
			if out.Connected {
				granted, err := hasScope(flags.GrantedScopes, integrations.GmailReadScope)
				if err != nil {
					return err
				}
				out.Connected = granted
			}
			if !out.Connected {
				out.Available = new(false)
			}
		case integrations.GoogleCalendar:
			configured, err := calendarSelection(tx)
			out.ReadSelectionConfigured = configured
			return err
		}
		return nil
	})
	return out, err
}

func hasScope(value any, scope string) (bool, error) {
	if !pyvalue.Truthy(value) {
		return false, nil
	}
	switch v := value.(type) {
	case []any:
		return slices.Contains(v, any(scope)), nil
	case string:
		return strings.Contains(v, scope), nil
	case map[string]any:
		_, ok := v[scope]
		return ok, nil
	default:
		return false, internalReadError()
	}
}

func (s *Store) onboarding(ctx context.Context, call apix.Call, _ struct{}) (integrations.Onboarding, error) {
	var out integrations.Onboarding
	err := s.readTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var row struct {
			Connected any `firestore:"connected"`
			Skipped   any `firestore:"onboarding_skipped"`
			Reauth    any `firestore:"reauth_required"`
			Reason    any `firestore:"reauth_reason"`
			Token     any `firestore:"access_token"`
		}
		if err := grant(tx, integrations.GoogleCalendar, &row); err != nil {
			return err
		}
		out = integrations.CalendarOnboarding(pyvalue.Truthy(row.Connected), pyvalue.Truthy(row.Skipped),
			pyvalue.Truthy(row.Reauth), pyvalue.Truthy(row.Token), text(row.Reason))
		if pyvalue.Truthy(row.Reauth) && row.Reason != nil && out.ReauthReason == nil {
			return internalReadError()
		}
		return nil
	})
	return out, err
}

func (s *Store) xStatus(ctx context.Context, call apix.Call, _ struct{}) (integrations.XStatus, error) {
	out := integrations.XStatus{Success: true}
	err := s.readTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var row struct {
			Connected any `firestore:"connected"`
			Handle    any `firestore:"handle"`
			Posts     any `firestore:"post_count"`
			Memories  any `firestore:"memory_count"`
			Syncing   any `firestore:"syncing"`
			Synced    any `firestore:"last_synced_at"`
			Source    any `firestore:"last_sync_source"`
		}
		row.Posts, row.Memories = int64(0), int64(0)
		if err := grant(tx, "x", &row); err != nil || !pyvalue.Truthy(row.Connected) {
			return err
		}
		out.Connected = true
		out.Handle, out.LastSyncedAt, out.LastSyncSource = text(row.Handle), text(row.Synced), text(row.Source)
		out.Syncing = pyvalue.Truthy(row.Syncing)
		postCount, memoryCount := integer(row.Posts), integer(row.Memories)
		if postCount == nil || memoryCount == nil ||
			row.Handle != nil && out.Handle == nil || row.Synced != nil && out.LastSyncedAt == nil || row.Source != nil && out.LastSyncSource == nil {
			return internalReadError()
		}
		out.PostCount, out.MemoryCount = *postCount, *memoryCount
		return nil
	})
	return out, err
}

type xPostsQuery struct {
	limit int
	kind  *string
}

type xPosts struct {
	Posts []map[string]any `json:"posts"`
}

func (s *Store) posts(ctx context.Context, call apix.Call, req xPostsQuery) (xPosts, error) {
	out := xPosts{Posts: []map[string]any{}}
	scan := docstore.GroupScan{Collection: "x_posts", Fields: []string{"id", "text", "created_at", "kind",
		"lang", "metrics", "updated_at", "ingested_at", "memory_extraction_status", "memory_extracted_at"}}
	limit := req.limit
	if req.kind == nil {
		scan.Orders = []docstore.ScanOrder{{Field: "created_at", Descending: true}}
		scan.DocumentIDDescending = true
	} else {
		scan.Filters = []docstore.Filter{{Field: "kind", Operator: "==", Value: *req.kind}}
		limit = -1
	}
	err := s.readTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		rows, err := scanChildren(tx, scan, limit)
		if err != nil {
			return err
		}
		if req.kind != nil {
			slices.SortStableFunc(rows, func(a, b docstore.ScanRow) int {
				return strings.Compare(postDate(b.Fields["created_at"]), postDate(a.Fields["created_at"]))
			})
		}
		out.Posts = make([]map[string]any, 0, min(len(rows), req.limit))
		for _, row := range rows[:min(len(rows), req.limit)] {
			for _, field := range []string{"created_at", "updated_at", "ingested_at", "memory_extracted_at"} {
				if t, ok := row.Fields[field].(time.Time); ok {
					row.Fields[field] = strings.Replace(pyvalue.DateTime(t, false), "Z", "+00:00", 1)
				}
			}
			out.Posts = append(out.Posts, row.Fields)
		}
		return nil
	})
	return out, err
}

func postDate(value any) string {
	if s := text(value); s != nil {
		return *s
	}
	if t, ok := value.(time.Time); ok {
		return pyvalue.DateTime(t, false)
	}
	return ""
}

func calendarSelection(tx docstore.TenantReadTx) (*bool, error) {
	data := struct {
		Selections any `firestore:"google_calendar_read_selections"`
	}{Selections: map[string]any{}}
	if _, err := tx.Get(nil, &data); err != nil {
		return nil, err
	}
	selections, ok := data.Selections.(map[string]any)
	if !ok {
		return nil, internalReadError()
	}
	return new(len(selections) > 0), nil
}
