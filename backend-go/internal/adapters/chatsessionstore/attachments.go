package chatsessionstore

import (
	"context"
	"errors"
	"net/url"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// WithFileCleanup supplies the OpenAI Files client used by session and desktop clears.
func (s *Store) WithFileCleanup(files *httpx.Client, key string) *Store {
	s.files = files
	s.fileKey = key
	return s
}

func (s *Store) cleanSessions(ctx context.Context, c apix.Call, scope chatsessions.MessageScope) error {
	if scope.SessionID != "" {
		return s.cleanSession(ctx, c, scope.SessionID)
	}
	var ids []string
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		ids = nil
		scan := docstore.GroupScan{Collection: sessions, Filters: []docstore.Filter{messageFilter(scope)}, Fields: []string{"file_ids"}, Limit: 500}
		for {
			rows, scanErr := tx.ScanChildren(nil, scan)
			if scanErr != nil {
				return scanErr
			}
			for _, row := range rows {
				if pyvalue.WithNumber(row.Fields["file_ids"]) {
					ids = append(ids, rowID(row))
				}
			}
			if len(rows) < scan.Limit {
				return nil
			}
			scan.AfterPath = rows[len(rows)-1].Path
		}
	})
	if err != nil {
		return err
	}
	for _, id := range ids {
		if err = s.cleanSession(ctx, c, id); err != nil {
			return err
		}
	}
	return nil
}

func attachmentIDs(row map[string]any) []string {
	if row["created_at"] != nil && datetime(row["created_at"]).IsZero() {
		return nil
	}
	for _, key := range []string{"openai_thread_id", "openai_assistant_id"} {
		if row[key] != nil && optionalText(row[key]) == nil {
			return nil
		}
	}
	if (row["app_id"] != nil || row["plugin_id"] != nil) && aliases(row) == nil {
		return nil
	}
	if _, ok := sessionIDs(row["message_ids"]); !ok {
		return nil
	}
	ids, _ := sessionIDs(row["file_ids"])
	return ids
}

func sessionIDs(value any) ([]string, bool) {
	if value == nil {
		return nil, true
	}
	items, ok := value.([]any)
	if !ok {
		return nil, false
	}
	ids := make([]string, len(items))
	for i, item := range items {
		id, valid := item.(string)
		if !valid {
			return nil, false
		}
		ids[i] = id
	}
	return ids, true
}

func checkHold(tx *docstore.Tx, uid string) (bool, error) {
	ref, err := docstore.Doc("legal_holds", uid)
	if err != nil {
		return false, err
	}
	var hold map[string]any
	found, err := tx.Get(ref, &hold)
	if err != nil || !found {
		return false, err
	}
	active, ok := hold["active"].(bool)
	if !ok || hold["schema_version"] != "legal_hold.v1" || (hold["issuer"] != "admin" && hold["issuer"] != "legal_hold_service") {
		return false, docstore.ErrPath
	}
	return active, nil
}

func (s *Store) cleanSession(ctx context.Context, c apix.Call, id string) error {
	owner := c.Tenant()
	ref, err := sessionRef(owner, id)
	if err != nil {
		return err
	}
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return err
	}
	var files []docstore.ScanRow
	err = s.docs.FencedRead(ctx, c, owner, func(tx *docstore.Tx) error {
		files = nil
		var row map[string]any
		found, readErr := tx.Get(ref, &row)
		if readErr != nil || !found {
			return readErr
		}
		ids := attachmentIDs(row)
		if len(ids) == 0 {
			return nil
		}
		held, holdErr := checkHold(tx, owner)
		if holdErr != nil || held {
			return holdErr
		}
		for batch := range slices.Chunk(ids, 30) {
			scan := docstore.GroupScan{Collection: "files", Filters: []docstore.Filter{{Field: "id", Operator: "in", Value: batch}}, Fields: []string{"id", "openai_file_id", "video"}, Limit: 500}
			rows, scanErr := tx.ScanChildren(parent, scan)
			if scanErr != nil {
				return scanErr
			}
			files = append(files, rows...)
		}
		return nil
	})
	if err != nil {
		return err
	}
	if err = s.removeObjects(ctx, c, files); err != nil {
		return err
	}
	for batch := range slices.Chunk(files, 499) {
		if err = s.docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
			return deleteAttachments(tx, owner, batch)
		}); err != nil {
			return err
		}
	}
	return nil
}

func (s *Store) removeObjects(ctx context.Context, c apix.Call, rows []docstore.ScanRow) error {
	for _, row := range rows {
		for _, id := range []string{textOr(row.Fields["openai_file_id"], ""), sourceField(row.Fields["video"], "strip_file_id")} {
			if err := s.removeObject(ctx, c, id); err != nil {
				return err
			}
		}
	}
	return nil
}
func (s *Store) removeObject(ctx context.Context, c apix.Call, id string) error {
	if id == "" {
		return nil
	}
	if s.files == nil || s.fileKey == "" {
		return errors.New("chat files unavailable")
	}
	if id == "." || id == ".." || strings.Contains(id, "/") {
		return docstore.ErrPath
	}
	if err := c.Err(); err != nil {
		return err
	}
	// Python return nils cleanup when a provider object is already gone or the request fails.
	if fault := s.files.Do(ctx, httpx.Request{Method: "DELETE", Path: "/files/" + url.PathEscape(id), Header: map[string]string{"Authorization": "Bearer " + s.fileKey}}); fault != nil && ctx.Err() != nil {
		return ctx.Err()
	}
	return nil
}

func deleteAttachments(tx *docstore.Tx, owner string, rows []docstore.ScanRow) error {
	held, err := checkHold(tx, owner)
	if err != nil || held {
		return err
	}
	for _, row := range rows {
		ref, refErr := docstore.Doc("users", owner, "files", textOr(row.Fields["id"], ""))
		if refErr != nil {
			return refErr
		}
		if err = tx.Delete(ref); err != nil {
			return err
		}
	}
	return nil
}
