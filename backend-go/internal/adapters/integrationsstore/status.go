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
)

func (s *Store) status(ctx context.Context, call apix.Call, key string) (integrations.Status, error) {
	out := integrations.Status{AppKey: key}
	if !integrations.ConnectionKey(key) {
		return out, responseError(http.StatusNotFound, apix.ReasonInvalidRequest, "Integration not found")
	}
	owner := call.Tenant()
	err := s.fenced(ctx, call, func(tx *docstore.Tx) error {
		grantKey := key
		if key == integrations.GoogleMail {
			grantKey = integrations.GoogleCalendar
		}
		var flags struct {
			Connected     any `firestore:"connected"`
			GrantedScopes any `firestore:"granted_scopes"`
		}
		if err := grant(tx, owner, grantKey, &flags); err != nil {
			return err
		}
		out.Connected = truth(flags.Connected)
		switch key {
		case integrations.GoogleMail:
			out.Connected = out.Connected && hasScope(flags.GrantedScopes, integrations.GmailReadScope)
			if !out.Connected {
				out.Available = new(false)
			}
		case integrations.GoogleCalendar:
			ref, err := docstore.Doc("users", owner)
			if err != nil {
				return err
			}
			var data struct {
				Selections map[string]any `firestore:"google_calendar_read_selections"`
			}
			if _, err := tx.Get(ref, &data); err != nil {
				return err
			}
			out.ReadSelectionConfigured = new(len(data.Selections) > 0)
		}
		return nil
	})
	return out, err
}

func hasScope(value any, scope string) bool {
	switch v := value.(type) {
	case []any:
		return slices.Contains(v, any(scope))
	case string:
		return strings.Contains(v, scope)
	default:
		return false
	}
}

func (s *Store) onboarding(ctx context.Context, call apix.Call, _ struct{}) (integrations.Onboarding, error) {
	owner := call.Tenant()
	var out integrations.Onboarding
	err := s.fenced(ctx, call, func(tx *docstore.Tx) error {
		var row struct {
			Connected any `firestore:"connected"`
			Skipped   any `firestore:"onboarding_skipped"`
			Reauth    any `firestore:"reauth_required"`
			Reason    any `firestore:"reauth_reason"`
			Token     any `firestore:"access_token"`
		}
		if err := grant(tx, owner, integrations.GoogleCalendar, &row); err != nil {
			return err
		}
		out = integrations.CalendarOnboarding(truth(row.Connected), truth(row.Skipped),
			truth(row.Reauth), truth(row.Token), text(row.Reason))
		if truth(row.Reauth) && row.Reason != nil && out.ReauthReason == nil {
			return responseError(http.StatusInternalServerError, readFailed, "Internal Server Error")
		}
		return nil
	})
	return out, err
}

func (s *Store) xStatus(ctx context.Context, call apix.Call, _ struct{}) (integrations.XStatus, error) {
	owner := call.Tenant()
	out := integrations.XStatus{Success: true}
	err := s.fenced(ctx, call, func(tx *docstore.Tx) error {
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
		if err := grant(tx, owner, "x", &row); err != nil || !truth(row.Connected) {
			return err
		}
		out.Connected = true
		out.Handle, out.LastSyncedAt, out.LastSyncSource = text(row.Handle), text(row.Synced), text(row.Source)
		out.Syncing = truth(row.Syncing)
		postCount, memoryCount := integer(row.Posts), integer(row.Memories)
		if postCount == nil || memoryCount == nil ||
			row.Handle != nil && out.Handle == nil || row.Synced != nil && out.LastSyncedAt == nil || row.Source != nil && out.LastSyncSource == nil {
			return responseError(http.StatusInternalServerError, readFailed, "Internal Server Error")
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
	owner := call.Tenant()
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
	err := s.fenced(ctx, call, func(tx *docstore.Tx) error {
		rows, err := scanChildren(tx, owner, scan, limit)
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
					row.Fields[field] = strings.Replace(timestamp(t), "Z", "+00:00", 1)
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
		return timestamp(t)
	}
	return ""
}
