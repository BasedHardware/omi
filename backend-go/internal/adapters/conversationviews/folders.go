package conversationviews

import (
	"context"
	"errors"
	"path"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

var _ folders.Views = (*Store)(nil)

// One renders the current owner view for a folder move.
func (s *Store) One(ctx context.Context, call apix.Call, id string) (folders.View, error) {
	row, err := s.ReadDetail(ctx, call, id, true)
	switch {
	case errors.Is(err, ErrMissing), errors.Is(err, ErrUnsupported), errors.Is(err, crypt.ErrUnreadable):
		return folders.View{}, &folders.ConversationNotFoundError{ID: id}
	case errors.Is(err, ErrLocked):
		return folders.View{}, folders.ErrConversationLocked
	case err != nil:
		return folders.View{}, err
	default:
		return folders.View{Body: conversations.Render(row)}, nil
	}
}

// InFolder reads one bounded folder window.
func (s *Store) InFolder(ctx context.Context, call apix.Call, folderID string, page folders.Page) ([]folders.View, error) {
	if page.Limit < 1 || page.Limit > 500 || page.Offset < 0 || page.Offset > 500 {
		return nil, folders.ErrViewsUnported
	}
	scan := conversationScan(page.Limit, page.Offset)
	scan.Filters = []docstore.Filter{{Field: "folder_id", Operator: "==", Value: folderID}}
	if !page.IncludeDiscarded {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "discarded", Operator: "==", Value: false})
	}
	result, err := s.readPage(ctx, call, scan, page.Limit, page.IncludeDiscarded, false)
	if err != nil {
		return nil, err
	}
	views := make([]folders.View, 0, len(result.Rows))
	for _, row := range result.Rows {
		views = append(views, folders.View{Body: conversations.Render(row)})
	}
	return views, nil
}

func conversationScan(limit, offset int) docstore.GroupScan {
	return docstore.GroupScan{
		Collection: "conversations", Fields: []string{"created_at"},
		Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}},
		Limit:  limit, Offset: offset, DocumentIDDescending: true,
	}
}

func (s *Store) readPage(ctx context.Context, call apix.Call, scan docstore.GroupScan, limit int, includeDiscarded, hideHome bool) (conversations.Page, error) {
	owner := call.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return conversations.Page{}, err
	}
	var result conversations.Page
	err = s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		candidates, scanErr := tx.ScanChildren(parent, scan)
		if scanErr != nil {
			return scanErr
		}
		scanned := min(limit, len(candidates))
		result = conversations.Page{
			Rows: make([]Detail, 0, scanned), Scanned: scanned, More: len(candidates) == limit,
		}
		for _, candidate := range candidates[:scanned] {
			detail, rowErr := s.listCandidate(tx, owner, path.Base(candidate.Path), includeDiscarded, hideHome)
			if errors.Is(rowErr, ErrMissing) || errors.Is(rowErr, ErrUnsupported) || errors.Is(rowErr, crypt.ErrUnreadable) {
				continue
			}
			if rowErr != nil {
				return rowErr
			}
			result.Rows = append(result.Rows, detail)
		}
		return nil
	})
	return result, err
}

func (s *Store) listCandidate(tx *docstore.Tx, owner, id string, includeDiscarded, hideHome bool) (Detail, error) {
	deleted, err := hasTombstone(tx, owner, id)
	if err != nil {
		return Detail{}, err
	}
	if deleted {
		return Detail{}, ErrMissing
	}
	ref, err := docstore.Doc("users", owner, "conversations", id)
	if err != nil {
		return Detail{}, err
	}
	var row storedDetail
	version, err := tx.GetVersion(ref, &row)
	if err != nil {
		return Detail{}, err
	}
	if version.IsZero() || row.MergedInto != "" || hideHome && row.HomeHidden {
		return Detail{}, ErrMissing
	}
	row.ID = id
	return s.decodeListRow(owner, row, version, includeDiscarded)
}
