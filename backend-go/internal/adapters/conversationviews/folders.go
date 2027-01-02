package conversationviews

import (
	"context"
	"encoding/json"
	"errors"
	"path"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

var _ folders.Views = (*Store)(nil)

// InFolder reads one bounded folder window.
func (s *Store) InFolder(ctx context.Context, call apix.Call, folderID string, page folders.Page) ([]folders.View, error) {
	if page.Limit < 1 || page.Limit > 1000 || page.Offset < 0 {
		return nil, folders.ErrViewsUnported
	}
	scan := conversationScan(page.Limit, page.Offset)
	scan.Filters = []docstore.Filter{{Field: "folder_id", Operator: "==", Value: folderID}}
	if !page.IncludeDiscarded {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "discarded", Operator: "==", Value: false})
	}
	folder := &folderPage{id: folderID}
	if s.list != nil {
		folder.history = s.freeHistory(ctx, call, conversations.DetailRead{Platform: page.Platform, AppVersion: page.AppVersion})
	}
	_, err := s.readPage(ctx, call, scan, pageOptions{folder: folder, archive: page.IncludeDiscarded})
	if err != nil {
		return nil, err
	}
	return folder.views, nil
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
		"sync_relevance_user_kept", "folder_user_set", "photos", "home_hidden", "home_hidden_reason", "pre_pairing_quarantined", "dream_duplicate_of", "v3_derived", "v3_recording_ids", "sync_merged_into", "deleted", "recording", "starred",
		"visibility", "is_locked", "discarded", "data_protection_level", "structured",
		"user_title", "transcript_segments", "transcript_segments_compressed",
		"manual_speaker_assignments", "manual_speaker_assignments_compressed",
		"sync_bridge_pending", "relevance_decision", "home_transcription_deadline_at",
		"episode_transcription_deadline_at", "home_transcription_pending_at", "episode_transcription_pending_at",
		"record_projection_revision", "record_upload_failed", "finalization_status", "record_audio_closed",
		"server_batch_audio_closed", "record_admitted_at", "home_transcription_queue_observed_at",
		"summary_completed_at", "summary_output_present", "summary_retryable", "capture_evidence", "capture_coverage", "client_processing",
		"client_device_id", "client_platform", "call_id", "uses_custom_stt", "private_cloud_sync_enabled", "external_data", "merge_target_job_id", "deleted_spans", "send_blocked_spans", "claims", "capture_time_trust", "capture_device_key", "device_key", "early_recording_opened", "manual_end",
		"has_content", "record_audio_partial", "record_upload_sessions", "summary_due_at", "sync_content_revision",
		"server_batch_audio_start", "server_batch_audio_end", "server_batch_audio_received",
	}
	scan.Fields = append(scan.Fields, playback.WithdrawalReadFields()...)
	return scan
}

type pageOptions struct {
	cards             *disclosure.Cards
	budget            *viewBudget
	pending           map[string]string
	now               time.Time
	archive, hideHome bool
	folder            *folderPage
}

func (s *Store) readPage(ctx context.Context, call apix.Call, scan docstore.GroupScan, opts pageOptions) (conversations.Page, error) {
	owner := call.Tenant()
	ctx, cancel, budget := s.viewContext(ctx)
	defer cancel()
	opts.budget = budget
	if opts.folder != nil {
		opts.now = budget.clk.Now()
		scan.Fields = nil
		scan.FullDocument = true
	} else {
		scan = pageScan(scan)
	}
	var result conversations.Page
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		result = conversations.Page{Rows: make([]Detail, 0, scan.Limit)}
		opts.pending = make(map[string]string)
		opts.cards = disclosure.OwnerPage(speechReader{tx, budget, pageMarkers{}}, owner).WithClaimedSources()
		if opts.folder != nil {
			opts.folder.reset(s, tx, owner, budget)
		}
		if err := s.fillPage(ctx, tx, owner, scan, opts, &result); err != nil {
			return err
		}
		s.admissions(tx, result.Rows, opts.pending, opts.now)
		return nil
	})
	if err != nil {
		return conversations.Page{}, err
	}
	if err := budget.charge(0); err != nil {
		return conversations.Page{}, err
	}
	return result, nil
}

// Archive and folder offsets count visible rows. Home advances over hidden storage rows. Resume tied timestamps by ID.
func (s *Store) fillPage(ctx context.Context, tx docstore.TenantReadTx, owner string, scan docstore.GroupScan, opts pageOptions, page *conversations.Page) error {
	limit := scan.Limit
	visibleOffset := opts.archive || opts.folder != nil
	skip := 0
	if visibleOffset || scan.Offset > 500 {
		skip, scan.Offset = scan.Offset, 0
	}
	var markers pageMarkers
	if opts.folder != nil {
		markers = pageMarkers{}
	}
	refills := 0
	scan.Limit = min(500, limit+min(skip, 500))
	for {
		rows, err := opts.budget.window(tx, &scan)
		if err != nil {
			return err
		}
		candidates, err := opts.folder.expand(tx, rows, opts.budget)
		if err != nil {
			return err
		}
		if markers != nil {
			if checkErr := markers.check(candidates, opts.budget, tx.DeletedConversations); checkErr != nil {
				return checkErr
			}
		}
		done, err := s.consumeWindow(ctx, tx, owner, candidates, opts, markers, &skip, page, limit)
		if err != nil || done || len(rows) < scan.Limit {
			return err
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return err
		}
		refills++
		scan.Limit = opts.refill(scan.Limit, limit, refills, page)
	}
}

// refill sizes the next window. List pages follow Python's _PageFill: the missing slots
// first, then doubling, within the hidden-row cap.
func (opts pageOptions) refill(previous, limit, refills int, page *conversations.Page) int {
	missing := limit - len(page.Rows)
	next := max(2*previous, missing)
	if opts.folder == nil {
		if refills == 1 {
			next = missing
		}
		next = min(next, missing+hiddenLimit-(page.Scanned-len(page.Rows)))
	}
	return min(500, next)
}

func (s *Store) consumeWindow(ctx context.Context, tx docstore.TenantReadTx, owner string, rows []docstore.ScanRow, opts pageOptions, markers pageMarkers, skip *int, page *conversations.Page, limit int) (bool, error) {
	if err := prepareWindow(opts.cards, rows); err != nil {
		return false, err
	}
	if err := opts.folder.checkSources(opts.cards, rows); err != nil {
		return false, err
	}
	visibleOffset := opts.archive || opts.folder != nil
	for _, candidate := range rows {
		if !visibleOffset && *skip > 0 {
			*skip--
			continue
		}
		err := visibleCandidate(candidate, opts, markers)
		if err == nil && *skip > 0 {
			*skip--
			continue
		}
		if err == nil {
			err = s.appendVisible(ctx, tx, owner, candidate, opts, page)
		}
		if err != nil && !errors.Is(err, ErrMissing) {
			return false, err
		}
		if err == nil || !visibleOffset {
			page.Scanned++
		}
		if opts.done(page, limit) {
			return true, nil
		}
	}
	return false, nil
}

const hiddenLimit = 512 // Python _HIDDEN_ROW_PAGE_SKIP_CAP

func (opts pageOptions) done(page *conversations.Page, limit int) bool {
	if opts.folder != nil {
		return page.Scanned == limit
	}
	page.More = len(page.Rows) == limit || page.Scanned-len(page.Rows) >= hiddenLimit
	return page.More
}

func dreamDuplicate(fields map[string]any) bool {
	id, ok := fields["dream_duplicate_of"].(string)
	return ok && id != ""
}

func (opts pageOptions) hidden(fields map[string]any) bool {
	if fields["status"] == "failed" || opts.hideHome && fields["home_hidden"] == true ||
		fields["recording"] == true {
		return true
	}
	if opts.archive {
		return false
	}
	row := visibilityFields(fields)
	return dreamDuplicate(fields) || row.pending(opts.now) || row.ruleDiscard()
}

func visibleCandidate(candidate docstore.ScanRow, opts pageOptions, markers pageMarkers) error {
	fields := candidate.Fields
	merged, ok := fields["sync_merged_into"].(string)
	if playback.Quarantined(fields) || opts.folder == nil && playback.Withdrawn(fields) || fields["deleted"] == true || opts.folder == nil && ok && merged != "" {
		return ErrMissing
	}
	if opts.folder != nil {
		visible, err := rowvisible.Visible(fields, readmodel.Visibility{IncludeDiscarded: opts.archive, Presentation: true, Now: opts.now})
		if err != nil {
			return err
		}
		if !visible {
			return ErrMissing
		}
	} else if opts.hidden(fields) {
		return ErrMissing
	}
	if markers != nil && markers.visible(candidateIDs(candidate)) != nil {
		return ErrMissing
	}
	return nil
}

func (s *Store) appendCandidate(tx docstore.TenantReadTx, owner string, candidate docstore.ScanRow, opts pageOptions, page *conversations.Page) error {
	detail, err := s.listCandidate(tx, owner, candidate, opts)
	switch {
	case errors.Is(err, crypt.ErrUnreadable):
		return ErrUnsupported
	case err != nil:
		return err
	}
	page.Rows = append(page.Rows, detail)
	return nil
}

func (s *Store) listCandidate(tx docstore.TenantReadTx, owner string, candidate docstore.ScanRow, opts pageOptions) (Detail, error) {
	id := path.Base(candidate.Path)
	fields := candidate.Fields
	fields["updated_at"] = candidate.UpdateTime
	row, err := storedProjection(fields)
	if err != nil {
		return Detail{}, err
	}
	if row.MergedInto != "" {
		return Detail{}, ErrMissing
	}
	row.ID = id
	if candidate.UpdateTime.IsZero() {
		return Detail{}, ErrUnsupported
	}
	// Visibility was checked before counting this row against the offset.
	if visibilityFields(fields).ruleDiscard() {
		row.Discarded = true
	}
	row.BridgePending, row.RelevanceDecision = nil, nil
	if !row.Locked {
		if err = s.hydrateDetailMultipart(tx, owner, id, &row, opts.archive, opts.budget); err != nil {
			return Detail{}, err
		}
	}
	row, fields, err = s.mixedStored(opts.cards, owner, fields, row)
	if err != nil {
		return Detail{}, err
	}
	_, opened := row.Transcript.(openedEnhancedParts)
	enhanced, compressed, locked := row.Protection == "enhanced" && !row.Locked && !opened, row.Compressed, row.Locked
	if enhanced {
		row.Transcript, row.Compressed, row.Protection = s.openEnhanced(owner, row), false, ""
	}
	wait := row.wait
	row.wait = captureWait{}
	detail, err := s.decodeListRow(owner, row, candidate.UpdateTime, opts.archive)
	if err == nil {
		row.ownerFields(&detail, wait)
		err = emptyCaptureNoise(&detail, fields, row, opts.now)
	}
	if enhanced {
		detail.Protection = "enhanced"
	}
	if enhanced || locked {
		// Python's list keeps the stored flag, even over a redacted transcript.
		detail.Compressed = compressed
	}
	if err == nil {
		detail.Stored, err = storedWire(fields)
	}
	if err == nil && wait.present(&detail, row, opts.now) {
		opts.pending[id] = row.UserTitle
	}
	return detail, err
}

// emptyCaptureNoise presents an expired empty capture as Python's home_step projection does.
func emptyCaptureNoise(d *Detail, fields map[string]any, row storedDetail, now time.Time) error {
	noise, unsure := staleEmptyCapture(fields, row, len(d.Segments), now)
	if unsure {
		return ErrUnsupported
	}
	if noise {
		d.Status, d.Title, d.Noise, d.SummaryRetryable = "completed", "No summary", true, new(false)
	}
	return nil
}

// openEnhanced decrypts a sealed transcript as Python's list read does: a transcript it
// cannot open reads as empty. Other stored forms pass through unchanged.
func (s *Store) openEnhanced(owner string, row storedDetail) any {
	sealed, ok := row.Transcript.(string)
	if !ok {
		return row.Transcript
	}
	raw, err := json.Marshal(sealed)
	if err != nil {
		return []any{}
	}
	segments, err := s.codec.Decode(owner, crypt.Transcript{Segments: raw, Compressed: row.Compressed})
	if err != nil {
		return []any{}
	}
	decoded := make([]any, len(segments))
	for i, segment := range segments {
		decoded[i] = segment
	}
	return decoded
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
		Source: str("source"), Status: str("status"),
		HomeHidden: projectedField[bool](fields, "home_hidden", &valid),
		Derived:    projectedField[bool](fields, "v3_derived", &valid), Duplicate: valueOr(str("dream_duplicate_of"), ""),
		MergedInto: valueOr(str("sync_merged_into"), ""), Deleted: flag("deleted"),
		Recording: projectedField[bool](fields, "recording", &valid), Starred: flag("starred"), Visibility: str("visibility"),
		Locked: flag("is_locked"), Discarded: flag("discarded"),
		Protection: valueOr(str("data_protection_level"), ""), UserTitle: valueOr(str("user_title"), ""),
		assignments: fields["manual_speaker_assignments"], assignmentsCompressed: fields["manual_speaker_assignments_compressed"],
		Transcript: fields["transcript_segments"], Compressed: flag("transcript_segments_compressed"),
		BridgePending: object("sync_bridge_pending"), RelevanceDecision: object("relevance_decision"),
		wait:     readWait(fields),
		UserKept: flag("sync_relevance_user_kept"), FolderUserSet: flag("folder_user_set"),
		retryable: projectedField[bool](fields, "summary_retryable", &valid),
		coverage:  publicCoverage(fields), client: fields["client_processing"],
	}
	if photos, ok := fields["photos"].([]any); ok {
		row.InlinePhotos = photos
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
			Category: note["category"],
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

func (s *Store) appendVisible(ctx context.Context, tx docstore.TenantReadTx, owner string, candidate docstore.ScanRow, opts pageOptions, page *conversations.Page) error {
	if opts.folder != nil {
		return s.projectFolder(ctx, tx, owner, candidate, opts)
	}
	return s.appendCandidate(tx, owner, candidate, opts, page)
}
