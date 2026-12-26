package chatsessionstore

import (
	"context"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const defaultTitle = "New Chat"

func sessionRef(owner, id string) (docstore.Ref, error) {
	return docstore.Doc("users", owner, sessions, id)
}

func projectSession(id string, fields map[string]any, now time.Time) chatsessions.Session {
	title := textOr(fields["title"], defaultTitle)
	count := integer(fields["message_count"])
	if value, exists := fields["message_count"]; exists && value == nil {
		if ids, ok := fields["message_ids"].([]any); ok {
			count = int64(len(ids))
		}
	}
	created, updated := datetime(fields["created_at"]), datetime(fields["updated_at"])
	if created.IsZero() {
		created = updated
		if created.IsZero() {
			created = now
		}
	}
	if updated.IsZero() {
		updated = created
	}
	app := aliases(fields)
	starred := fields["starred"] == true
	return chatsessions.Session{
		ID: id, Title: title, Preview: optionalText(fields["preview"]), CreatedAt: chatsessions.Timestamp{Time: created},
		UpdatedAt: chatsessions.Timestamp{Time: updated}, MessageCount: count, Starred: starred, AppID: app, PluginID: app,
		Channel: optionalText(fields["channel"]), ChannelLink: optionalText(fields["channel_link_id"]),
		Surface: optionalText(fields["surface"]),
	}
}

// Create persists a v2 session header.
func (s *Store) Create(ctx context.Context, call apix.Call, req chatsessions.CreateSession) (chatsessions.Session, error) {
	id, owner, now := s.id(), call.Tenant(), s.now()
	ref, err := sessionRef(owner, id)
	if err != nil {
		return chatsessions.Session{}, storageError(err)
	}
	title := defaultTitle
	if req.Title != nil && *req.Title != "" {
		title = *req.Title
	}
	var app any
	if req.AppID != nil {
		app = *req.AppID
	}
	fields := map[string]any{
		"id": id, "title": title, "preview": nil, "created_at": now, "updated_at": now,
		"app_id": app, "plugin_id": app, "message_count": int64(0), "starred": false,
	}
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error { return tx.Create(ref, fields) })
	return projectSession(id, fields, now), storageError(err)
}

// Get projects one session by document ID.
func (s *Store) Get(ctx context.Context, call apix.Call, id string) (chatsessions.Session, error) {
	var fields map[string]any
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		return sessionResult(tx.Get([]string{sessions, id}, &fields))
	})
	return sessionResponse(id, fields, s.now(), err)
}

// Patch updates a session header in its deletion fence.
func (s *Store) Patch(ctx context.Context, call apix.Call, req chatsessions.SessionPatch) (chatsessions.Session, error) {
	owner, now := call.Tenant(), s.now()
	ref, err := sessionRef(owner, req.ID)
	if err != nil {
		return chatsessions.Session{}, sessionMissing()
	}
	updates := map[string]any{"updated_at": now}
	if req.Title != nil {
		updates["title"] = *req.Title
	}
	if req.Starred != nil {
		updates["starred"] = *req.Starred
	}
	var fields map[string]any
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		if readErr := sessionResult(tx.Get(ref, &fields)); readErr != nil {
			return readErr
		}
		maps.Copy(fields, updates)
		return tx.Update(ref, updates)
	})
	return sessionResponse(req.ID, fields, now, err)
}

func sessionResult(exists bool, err error) error {
	if err == nil && !exists {
		return sessionMissing()
	}
	return err
}

// List pages the owner's sessions in app and star scope.
func (s *Store) List(ctx context.Context, call apix.Call, req chatsessions.SessionList) ([]chatsessions.Session, error) {
	now := s.now()
	scan := docstore.GroupScan{
		Collection: sessions, Filters: []docstore.Filter{messageFilter(chatsessions.MessageScope{AppID: req.AppID})},
		Orders: []docstore.ScanOrder{{Field: "updated_at", Descending: true}}, DocumentIDDescending: true,
		Fields: []string{"title", "preview", "created_at", "updated_at", "app_id", "plugin_id",
			"message_count", "message_ids", "starred", "channel", "channel_link_id", "surface"},
	}
	if req.Starred != nil {
		scan.Filters = append(scan.Filters, equal("starred", *req.Starred))
	}
	owner := call.Tenant()
	var result []chatsessions.Session
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var readErr error
		var extra []docstore.ScanRow
		if req.AppID == nil && s.channels.enabled(tx, owner) {
			extra, readErr = visibleChannels(tx, scan.Fields)
			if readErr != nil {
				return readErr
			}
		}
		result, readErr = mergeChannels(tx, scan, req, now, extra)
		return readErr
	})
	return result, storageError(err)
}

func listSessions(tx docstore.TenantReadTx, scan docstore.GroupScan, req chatsessions.SessionList,
	now time.Time) ([]chatsessions.Session, error) {
	scan.Offset = min(req.Offset, 500)
	offset := req.Offset - scan.Offset
	budget := maxScanRows - scan.Offset
	result := make([]chatsessions.Session, 0, req.Limit)
	for budget > 0 {
		scan.Limit = min(500, budget, min(offset, 500)+req.Limit-len(result))
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, err
		}
		budget -= len(rows)
		skip := min(offset, len(rows))
		offset -= skip
		for _, row := range rows[skip:] {
			session, projectErr := sessionResponse(rowID(row), row.Fields, now, nil)
			if projectErr != nil {
				return nil, projectErr
			}
			result = append(result, session)
		}
		if len(rows) < scan.Limit || len(result) == req.Limit {
			return result, nil
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return nil, err
		}
	}
	return nil, gatedHistory()
}

// Missing dates get legacy defaults. A present invalid date fails FastAPI response validation.
func sessionResponse(id string, fields map[string]any, now time.Time, err error) (chatsessions.Session, error) {
	if err != nil {
		return chatsessions.Session{}, storageError(err)
	}
	for _, name := range []string{"created_at", "updated_at"} {
		if fields[name] == nil {
			continue
		}
		parsed, ok := pyDatetime(fields[name])
		if !ok {
			return chatsessions.Session{}, invalidSession()
		}
		fields[name] = parsed.t
	}
	return projectSession(id, fields, now), nil
}

func invalidSession() error {
	return &apix.Error{Status: 500, Reason: chatsessions.StoreFailed, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}
