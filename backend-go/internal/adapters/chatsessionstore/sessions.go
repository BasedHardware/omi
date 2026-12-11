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
	owner := call.Tenant()
	ref, err := sessionRef(owner, id)
	if err != nil {
		return chatsessions.Session{}, sessionMissing()
	}
	var fields map[string]any
	err = s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		return getSession(tx, ref, &fields)
	})
	return projectSession(id, fields, s.now()), storageError(err)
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
		if readErr := getSession(tx, ref, &fields); readErr != nil {
			return readErr
		}
		maps.Copy(fields, updates)
		return tx.Update(ref, updates)
	})
	return projectSession(req.ID, fields, now), storageError(err)
}

func getSession(tx *docstore.Tx, ref docstore.Ref, fields *map[string]any) error {
	exists, err := tx.Get(ref, fields)
	if err == nil && !exists {
		return sessionMissing()
	}
	return err
}

// List pages the owner's sessions in app and star scope.
func (s *Store) List(ctx context.Context, call apix.Call, req chatsessions.SessionList) ([]chatsessions.Session, error) {
	owner, now := call.Tenant(), s.now()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, storageError(err)
	}
	scan := docstore.GroupScan{
		Collection: sessions, Filters: []docstore.Filter{messageFilter(chatsessions.MessageScope{AppID: req.AppID})},
		Orders: []docstore.ScanOrder{{Field: "updated_at", Descending: true}}, DocumentIDDescending: true,
		Fields: []string{"title", "preview", "created_at", "updated_at", "app_id", "plugin_id",
			"message_count", "message_ids", "starred", "channel", "channel_link_id", "surface"},
	}
	if req.Starred != nil {
		scan.Filters = append(scan.Filters, equal("starred", *req.Starred))
	}
	var result []chatsessions.Session
	err = s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		var readErr error
		result, readErr = listSessions(tx, parent, scan, req, now)
		return readErr
	})
	return result, storageError(err)
}

func listSessions(tx *docstore.Tx, parent docstore.Ref, scan docstore.GroupScan, req chatsessions.SessionList,
	now time.Time) ([]chatsessions.Session, error) {
	offset := req.Offset
	for offset > 500 {
		scan.Limit = 500
		rows, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return nil, err
		}
		if len(rows) < scan.Limit {
			return []chatsessions.Session{}, nil
		}
		advance(&scan, rows[len(rows)-1])
		offset -= len(rows)
	}
	scan.Limit, scan.Offset = req.Limit, offset
	if scan.AfterPath != "" {
		scan.Limit, scan.Offset = min(500, offset+req.Limit), 0
	}
	result := make([]chatsessions.Session, 0, req.Limit)
	for {
		rows, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return nil, err
		}
		if scan.AfterPath == "" {
			offset = 0 // Firestore already applied the offset.
		}
		skip := min(offset, len(rows))
		offset -= skip
		for _, row := range rows[skip:] {
			result = append(result, projectSession(rowID(row), row.Fields, now))
		}
		if len(rows) < scan.Limit || len(result) == req.Limit {
			return result, nil
		}
		advance(&scan, rows[len(rows)-1])
		scan.Limit, scan.Offset = offset+req.Limit-len(result), 0
	}
}
