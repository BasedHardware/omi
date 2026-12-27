package chatsessionstore

import (
	"context"
	"errors"
	"math"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func mobileScan(scope chatsessions.MessageScope) docstore.GroupScan {
	scan := historyScan(scope)
	scan.Fields = append(scan.Fields, "source_conversation_id", "provenance", "candidate", "evidence_set", "conversation_id", "source_type", "source_id")
	return scan
}

// MobileMessages resolves the current session and hydrates its visible page in one snapshot.
func (s *Store) MobileMessages(ctx context.Context, call apix.Call, req chatsessions.MessageQuery) ([]chatsessions.Message, error) {
	var rows []docstore.ScanRow
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		scope, err := mobileScope(tx, req.MessageScope)
		if err != nil {
			return err
		}
		scan := mobileScan(scope)
		rows, _, _, err = scanHistory(tx, scan, req, false, math.MaxInt)
		if err != nil {
			return err
		}
		if err := filterSources(tx, rows); err != nil {
			return err
		}
		if err := attach(tx, rows, "memories", "conversations"); err != nil {
			return err
		}
		return attach(tx, rows, "files", "files")
	})
	if err != nil {
		return nil, storageError(err)
	}
	return s.mobilePage(ctx, call.Tenant(), rows)
}

func (s *Store) mobilePage(ctx context.Context, owner string, rows []docstore.ScanRow) ([]chatsessions.Message, error) {
	out := make([]chatsessions.Message, 0, len(rows))
	for _, row := range rows {
		if err := s.thumbs.signMessage(ctx, owner, row.Fields); err != nil {
			return nil, err
		}
		msg, err := storedMessage(row.Fields)
		if errors.Is(err, errMalformedMessage) {
			continue
		}
		if err != nil {
			return nil, storageError(err)
		}
		if row.Fields["data_protection_level"] == "enhanced" {
			if s.codec == nil {
				return nil, gatedHistory()
			}
			// Python accepts legacy plain text in rows marked enhanced.
			if plain, openErr := s.messageText(owner, textOr(row.Fields["text"], ""), "enhanced"); openErr == nil {
				msg["text"] = plain
			}
		}
		out = append(out, msg)
	}
	return out, nil
}

func mobileScope(tx docstore.TenantReadTx, scope chatsessions.MessageScope) (chatsessions.MessageScope, error) {
	if scope.SessionID != "" {
		var header map[string]any
		return scope, sessionResult(tx.Get([]string{sessions, scope.SessionID}, &header))
	}
	scan := docstore.GroupScan{Collection: sessions, Filters: []docstore.Filter{messageFilter(scope)}, Fields: []string{"created_at"}, Limit: 1,
		Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true}
	rows, err := tx.ScanChildren(nil, scan)
	if err == nil && len(rows) == 0 {
		scan.Orders = nil
		scan.DocumentIDDescending = false
		rows, err = tx.ScanChildren(nil, scan)
	}
	if len(rows) > 0 {
		scope.SessionID = rowID(rows[0])
	}
	return scope, err
}

func linkedIDs(rows []docstore.ScanRow, key string) []string {
	var ids []string
	for _, row := range rows {
		items := listItems(row.Fields[key+"_id"])
		for _, item := range items {
			if id, ok := item.(string); ok {
				ids = append(ids, id)
			}
		}
	}
	return ids
}

func attach(tx docstore.TenantReadTx, rows []docstore.ScanRow, key, collection string) error {
	ids := linkedIDs(rows, key)
	docs, err := tx.GetMany(collection, ids)
	if err != nil {
		return err
	}
	byID := make(map[string]map[string]any)
	for i, doc := range docs {
		if !doc.Exists || key == "memories" && quarantined(doc.Fields) {
			continue
		}
		id := ids[i]
		if key == "files" {
			delete(doc.Fields, "document_text")
			id = textOr(doc.Fields["id"], "")
		}
		byID[id] = doc.Fields
	}
	for _, row := range rows {
		items := listItems(row.Fields[key+"_id"])
		links := make([]any, 0, len(items))
		for _, item := range items {
			if id, ok := item.(string); ok && byID[id] != nil {
				links = append(links, byID[id])
			}
		}
		row.Fields[key] = links
	}
	return nil
}
