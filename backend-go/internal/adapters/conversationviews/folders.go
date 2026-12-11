package conversationviews

import (
	"context"
	"errors"
	"path"
	"time"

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
	result, err := s.readPage(ctx, call, scan, page.Limit, page.IncludeDiscarded, false, true)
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

func pageScan(scan docstore.GroupScan) docstore.GroupScan {
	scan.Fields = []string{
		"id", "created_at", "updated_at", "arrival_at", "recorded_start", "recorded_end", "clock",
		"language", "apps_results", "has_photos", "record_lane_owner", "deferred", "started_at", "finished_at", "folder_id", "source", "status",
		"home_hidden", "sync_merged_into", "deleted", "recording", "starred",
		"visibility", "is_locked", "discarded", "data_protection_level", "structured",
		"user_title", "transcript_segments", "transcript_segments_compressed",
		"sync_bridge_pending", "relevance_decision", "home_transcription_deadline_at",
		"episode_transcription_deadline_at",
	}
	return scan
}

func (s *Store) readPage(ctx context.Context, call apix.Call, scan docstore.GroupScan, limit int, includeDiscarded, hideHome, folderList bool) (conversations.Page, error) {
	owner := call.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return conversations.Page{}, err
	}
	var result conversations.Page
	err = s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		candidates, scanErr := tx.ScanChildren(parent, pageScan(scan))
		if scanErr != nil {
			return scanErr
		}
		scanned := min(limit, len(candidates))
		result = conversations.Page{
			Rows: make([]Detail, 0, scanned), Scanned: scanned, More: len(candidates) == limit,
		}
		return s.projectPage(tx, owner, parent, candidates[:scanned], includeDiscarded, hideHome, folderList, &result)
	})
	return result, err
}

func (s *Store) projectPage(tx *docstore.Tx, owner string, parent docstore.Ref, candidates []docstore.ScanRow, includeDiscarded, hideHome, folderList bool, result *conversations.Page) error {
	checkTombstones, probeErr := pageNeedsTombstoneChecks(tx, parent, len(candidates))
	if probeErr != nil {
		return probeErr
	}
	for _, candidate := range candidates {
		detail, rowErr := s.listCandidate(tx, owner, candidate, includeDiscarded, hideHome, checkTombstones, folderList)
		if errors.Is(rowErr, ErrMissing) || errors.Is(rowErr, ErrUnsupported) || errors.Is(rowErr, crypt.ErrUnreadable) {
			continue
		}
		if rowErr != nil {
			return rowErr
		}
		result.Rows = append(result.Rows, detail)
	}
	return nil
}

// An empty tombstone collection in this snapshot rules out every marker on the page.
// Limit the probe to one document so an owner with tombstones adds at most one read.
func pageNeedsTombstoneChecks(tx *docstore.Tx, parent docstore.Ref, scanned int) (bool, error) {
	if scanned < 2 {
		return true, nil
	}
	rows, err := tx.ScanChildren(parent, docstore.GroupScan{
		Collection: "deleted_conversations", Fields: []string{"__name__"}, Limit: 1,
	})
	return len(rows) != 0, err
}

func (s *Store) listCandidate(tx *docstore.Tx, owner string, candidate docstore.ScanRow, includeDiscarded, hideHome, checkTombstones, folderList bool) (Detail, error) {
	id := path.Base(candidate.Path)
	if checkTombstones {
		deleted, err := hasTombstone(tx, owner, id)
		if err != nil {
			return Detail{}, err
		}
		if deleted {
			return Detail{}, ErrMissing
		}
	}
	row, err := storedProjection(candidate.Fields)
	if err != nil {
		return Detail{}, err
	}
	if candidate.UpdateTime.IsZero() || row.MergedInto != "" || hideHome && row.HomeHidden {
		return Detail{}, ErrMissing
	}
	row.ID = id
	if !folderList {
		return s.decodeListRow(owner, row, candidate.UpdateTime, includeDiscarded)
	}
	return s.decodeFolderRow(owner, row, includeDiscarded)
}

func (s *Store) decodeFolderRow(owner string, row storedDetail, includeDiscarded bool) (Detail, error) {
	if row.Compressed && !row.Locked {
		return Detail{}, crypt.ErrUnreadable
	}
	userTitle := row.UserTitle
	row.UserTitle = ""
	detail, err := s.decodeListRow(owner, row, row.UpdatedAt, includeDiscarded)
	if err != nil {
		return Detail{}, err
	}
	row.UserTitle = userTitle
	applyHoldTitle(&detail, row)
	detail.StoredTiming = &conversations.Timing{Arrival: row.Arrival, Start: row.RecordedStart, End: row.RecordedEnd, Clock: row.Clock}
	return detail, nil
}

func storedProjection(fields map[string]any) (storedDetail, error) {
	valid := true
	str := func(key string) *string { return projectedField[string](fields, key, &valid) }
	flag := func(key string) bool {
		value := projectedField[bool](fields, key, &valid)
		return value != nil && *value
	}
	stamp := func(key string) *time.Time { return projectedField[time.Time](fields, key, &valid) }
	object := func(key string) map[string]any {
		value := projectedField[map[string]any](fields, key, &valid)
		if value == nil {
			return nil
		}
		return *value
	}
	row := storedDetail{
		ID: valueOr(str("id"), ""), Language: str("language"), HasPhotos: flag("has_photos"),
		Arrival: stamp("arrival_at"), RecordedStart: stamp("recorded_start"), RecordedEnd: stamp("recorded_end"), Clock: str("clock"),
		Deferred: flag("deferred"), RecordLaneOwner: valueOr(str("record_lane_owner"), ""),
		StartedAt: stamp("started_at"), FinishedAt: stamp("finished_at"), FolderID: str("folder_id"),
		Source: str("source"), Status: str("status"), HomeHidden: flag("home_hidden"),
		MergedInto: valueOr(str("sync_merged_into"), ""), Deleted: flag("deleted"),
		Recording: flag("recording"), Starred: flag("starred"), Visibility: str("visibility"),
		Locked: flag("is_locked"), Discarded: flag("discarded"),
		Protection: valueOr(str("data_protection_level"), ""), UserTitle: valueOr(str("user_title"), ""),
		Transcript: fields["transcript_segments"], Compressed: flag("transcript_segments_compressed"),
		BridgePending: object("sync_bridge_pending"), RelevanceDecision: object("relevance_decision"),
		TranscriptionDue: stamp("home_transcription_deadline_at"), EpisodeTranscriptDue: stamp("episode_transcription_deadline_at"),
	}
	if updated := stamp("updated_at"); updated != nil {
		row.UpdatedAt = *updated
	}
	if created := stamp("created_at"); created != nil {
		row.CreatedAt = *created
	}
	if note := object("structured"); note != nil {
		row.Structured = &storedNote{
			Emoji:    projectedField[string](note, "emoji", &valid),
			Category: projectedField[string](note, "category", &valid),
			Gist:     valueOr(projectedField[string](note, "gist", &valid), ""),
			Sections: noteArray(note, "sections", &valid), Events: noteArray(note, "events", &valid),
			ActionItems: noteArray(note, "action_items", &valid),
			Title:       valueOr(projectedField[string](note, "title", &valid), ""),
			Overview:    valueOr(projectedField[string](note, "overview", &valid), ""),
		}
	}
	if !valid {
		return storedDetail{}, ErrUnsupported
	}
	if !row.Locked {
		var err error
		row.AppResults, err = appResults(fields["apps_results"])
		if err != nil {
			return storedDetail{}, err
		}
	}
	return row, nil
}

func noteArray(note map[string]any, key string, valid *bool) []any {
	if items := projectedField[[]any](note, key, valid); items != nil {
		return *items
	}
	return nil
}

func projectedField[T any](fields map[string]any, key string, valid *bool) *T {
	raw := fields[key]
	if raw == nil {
		return nil
	}
	value, ok := raw.(T)
	if !ok {
		*valid = false
		return nil
	}
	return &value
}
