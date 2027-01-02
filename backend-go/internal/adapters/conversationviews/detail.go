// Package conversationviews reads the conversation detail snapshot for the staged Go port.
package conversationviews

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"log/slog"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/pagecursor"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

var (
	// ErrMissing means the row is absent or excluded from this read.
	ErrMissing = conversations.ErrMissing
	// ErrLocked means the stored conversation requires a paid plan.
	ErrLocked = conversations.ErrLocked
	// ErrUnsupported means this draft cannot project the stored row yet.
	ErrUnsupported = conversations.ErrUnsupported
)

// Store reads a tenant's conversation documents through their deletion fence.
type Store struct {
	// CountUnreadableMCP counts cards returned without verifiable speech.
	CountUnreadableMCP func(float64)
	ObserveDamage      func()

	// CardHome carries the recording read switch even for stores without list reads.
	CardHome      readmodel.HomeConfig
	speechCursor  pagecursor.Codec
	speechHistory func(context.Context, apix.Call) (string, bool)
	docs          *docstore.Store
	batchStage    string
	log           *slog.Logger
	codec         crypt.Codec
	shares        ShareIndex
	recordings    RecordingObjects
	list          *listRead
}

// New constructs a read adapter with the configured transcript codec.
func New(docs *docstore.Store, codec crypt.Codec) *Store {
	return &Store{docs: docs, codec: codec}
}

// Detail is the supported owner view.
type Detail = conversations.Detail

// Segment is a decoded transcript turn.
type Segment = conversations.Segment

// RecordingObjects checks the owner-scoped recording object without downloading it.
type RecordingObjects interface {
	Exists(context.Context, string, string) (bool, error)
}

// ShareIndex resolves a public share link to a candidate owner.
type ShareIndex interface {
	Get(context.Context, string) (string, bool, error)
}

// WithMedia adds the draft's optional share index and recording object reader.
func (s *Store) WithMedia(shares ShareIndex, recordings RecordingObjects) *Store {
	s.shares, s.recordings = shares, recordings
	return s
}

type storedDetail struct {
	photoAllowed      func(time.Time) bool
	mixedFields       readmodel.Row
	recordingIDs      []string
	mcpRevision       string
	mcpCorrection     string
	Language          *string                   `firestore:"language"`
	AppResults        []conversations.AppResult `firestore:"apps_results"`
	HasPhotos         bool                      `firestore:"has_photos"`
	UpdatedAt         time.Time                 `firestore:"-"`
	Arrival           *time.Time                `firestore:"arrival_at"`
	RecordedStart     *time.Time                `firestore:"recorded_start"`
	RecordedEnd       *time.Time                `firestore:"recorded_end"`
	Clock             *string                   `firestore:"clock"`
	ID                string                    `firestore:"id"`
	CreatedAt         time.Time                 `firestore:"created_at"`
	StartedAt         *time.Time                `firestore:"started_at"`
	FinishedAt        *time.Time                `firestore:"finished_at"`
	FolderID          *string                   `firestore:"folder_id"`
	Source            *string                   `firestore:"source"`
	Status            *string                   `firestore:"status"`
	HomeHidden        *bool                     `firestore:"home_hidden"`
	MergedInto        string                    `firestore:"sync_merged_into"`
	Deleted           bool                      `firestore:"deleted"`
	RecordLaneOwner   string                    `firestore:"record_lane_owner"`
	Deferred          bool                      `firestore:"deferred"`
	Derived           *bool                     `firestore:"v3_derived"`
	Duplicate         string                    `firestore:"dream_duplicate_of"`
	Recording         *bool                     `firestore:"recording"`
	Starred           bool                      `firestore:"starred"`
	Visibility        *string                   `firestore:"visibility"`
	Locked            bool                      `firestore:"is_locked"`
	Discarded         bool                      `firestore:"discarded"`
	Protection        string                    `firestore:"data_protection_level"`
	Structured        *storedNote               `firestore:"structured"`
	UserTitle         string                    `firestore:"user_title"`
	Transcript        any                       `firestore:"transcript_segments"`
	Compressed        bool                      `firestore:"transcript_segments_compressed"`
	UserKept          bool                      `firestore:"sync_relevance_user_kept"`
	FolderUserSet     bool                      `firestore:"folder_user_set"`
	InlinePhotos      []any                     `firestore:"photos"`
	BridgePending     map[string]any            `firestore:"sync_bridge_pending"`
	RelevanceDecision map[string]any            `firestore:"relevance_decision"`

	assignments           any
	assignmentsCompressed any

	wait      captureWait
	retryable *bool
	coverage  string
	client    any
}

type storedNote struct {
	Gist        string  `firestore:"gist"`
	Sections    []any   `firestore:"sections"`
	Events      []any   `firestore:"events"`
	ActionItems []any   `firestore:"action_items"`
	Emoji       *string `firestore:"emoji"`
	Category    any     `firestore:"category"`
	Title       string  `firestore:"title"`
	Overview    string  `firestore:"overview"`
}

// ReadDetail reads the deletion marker, tombstone and conversation in one snapshot.
func (s *Store) ReadDetail(ctx context.Context, call apix.Call, id string, includeDiscarded bool) (Detail, error) {
	return s.readDetail(ctx, call, conversations.DetailQuery{ID: id, IncludeDiscarded: includeDiscarded})
}

func (s *Store) readDetail(ctx context.Context, call apix.Call, query conversations.DetailQuery) (Detail, error) {
	id, includeDiscarded := query.ID, query.IncludeDiscarded
	owner := call.Tenant()
	ctx, cancel, budget := s.viewContext(ctx)
	defer cancel()
	// Reserve the tombstone and parent before opening the read-only snapshot.
	if err := budget.charge(2); err != nil {
		return Detail{}, err
	}
	var detail Detail
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		detail = Detail{}
		row, version, err := readOwnerRow(tx, owner, id)
		if err != nil {
			return err
		}
		if err = visibleFor(&row, query); err != nil {
			return err
		}
		if hydrateErr := s.hydrateDetailMultipart(tx, owner, id, &row, includeDiscarded, budget); hydrateErr != nil {
			return hydrateErr
		}
		row, version, err = s.discloseOwner(tx, budget, owner, row, version)
		if err != nil {
			return err
		}
		wait := row.wait
		row.wait = captureWait{}
		detail, err = s.decodeOwnerDetail(owner, row, version, includeDiscarded)
		if err != nil {
			return err
		}
		row.ownerFields(&detail, wait)
		if row.readablePhotos() {
			detail.Photos, err = readPhotos(tx, []string{"conversations", id}, min(500, budget.MaxDocuments-budget.Charged), row.photoAllowed)
		}
		if err != nil {
			return err
		}
		if wait.present(&detail, row, query.Now) {
			rows := []Detail{detail}
			s.admissions(tx, rows, map[string]string{id: row.UserTitle}, query.Now)
			detail = rows[0]
		}
		return err
	})
	if err != nil {
		return Detail{}, err
	}
	if err := budget.charge(0); err != nil {
		return Detail{}, err
	}
	return detail, nil
}

func (row storedDetail) readablePhotos() bool {
	return row.HasPhotos && !row.hasMalformedEnhancedTranscript()
}

func (row storedDetail) checkSource(source *string) error {
	if source == nil {
		return nil
	}
	if *source != "omi" {
		return conversations.ErrSource
	}
	if valueOr(row.Source, "") != "omi" {
		return ErrMissing
	}
	return nil
}

// Only the snapshot reader can produce this type. An inline Firestore array
// must never bypass the enhanced owner-detail protection check.
type openedEnhancedParts []any

func (s *Store) hydrateDetailMultipart(tx docstore.TenantReadTx, owner, id string, row *storedDetail, includeDiscarded bool, budget *viewBudget) error {
	manifest, ok := row.Transcript.(map[string]any)
	if !ok || manifest["format"] != multipartFormat ||
		rules.Detail(row.access(), includeDiscarded) != rules.Visible {
		return nil
	}
	enhanced := row.Protection == "enhanced"
	if enhanced {
		if manifest["body_codec"] != "owner_encrypted_binary_v2" {
			return crypt.ErrUnreadable
		}
	} else if row.Protection != "standard" {
		return nil
	}
	if keys, ok := manifest["parts"].([]any); ok && len(keys) <= maxParts {
		if err := budget.charge(len(keys)); err != nil {
			return err
		}
	}
	parts, err := readMultipart(tx, owner, id, manifest, s.codec)
	if err != nil {
		return err
	}
	if enhanced {
		data := map[string]any{
			"transcript_segments":                   parts.Segments,
			"manual_speaker_assignments":            row.assignments,
			"manual_speaker_assignments_compressed": row.assignmentsCompressed,
		}
		reveal := func(raw any, compressed bool) (any, error) {
			return storedcodec.RevealJSON(s.codec, owner, raw, compressed)
		}
		// The folder wire model never exposes recurring voice IDs.
		if err := rowprep.PrepareSpeakers(data, parts.PartEnds, owner, s.codec, budget.clk.Now(), nil, reveal); err != nil {
			return err
		}
		turns, ok := data["transcript_segments"].([]any)
		if !ok {
			return crypt.ErrUnreadable
		}
		row.Transcript = openedEnhancedParts(turns)
	} else {
		row.Transcript, row.Compressed = parts.Segments, false
	}
	return nil
}

func (s *Store) decodeOwnerDetail(owner string, row storedDetail, version time.Time, includeDiscarded bool) (Detail, error) {
	if !row.hasMalformedEnhancedTranscript() {
		return s.decodeDetail(owner, row, version, includeDiscarded, row.canProjectLegacyPending())
	}
	// Python owner detail keeps note metadata when legacy enhanced transcript decoding fails.
	row.Transcript, row.Compressed, row.Protection = nil, false, ""
	row.AppResults = nil
	detail, err := s.decodeDetail(owner, row, version, includeDiscarded, false)
	if err != nil {
		return Detail{}, err
	}
	detail.Protection = "enhanced"
	return detail, nil
}

func (row storedDetail) hasMalformedEnhancedTranscript() bool {
	raw, ok := row.Transcript.(string)
	if row.Protection != "enhanced" || !ok || row.Compressed || json.Valid([]byte(raw)) {
		return false
	}
	decoded, err := base64.StdEncoding.DecodeString(raw)
	return err != nil || len(decoded) < 28 // AES-GCM nonce and authentication tag.
}

func readOwnerRow(tx docstore.TenantReadTx, owner, id string, fields ...string) (storedDetail, time.Time, error) {
	_, err := docstore.Doc("users", owner, "conversations", id)
	if err != nil {
		return storedDetail{}, time.Time{}, ErrMissing
	}
	deleted, err := hasTombstone(tx, id)
	if err != nil {
		return storedDetail{}, time.Time{}, err
	}
	if deleted {
		return storedDetail{}, time.Time{}, ErrMissing
	}
	// TenantReadTx.Get omits the snapshot version. Seek directly to the ID
	// and require an exact path match before decoding the single result.
	target := "users/" + owner + "/conversations/" + id
	rows, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: "conversations", StartPath: target, Limit: 1, FullDocument: len(fields) == 0, Fields: fields})
	if err != nil {
		return storedDetail{}, time.Time{}, err
	}
	if len(rows) == 0 || rows[0].Path != target || playback.Quarantined(rows[0].Fields) || playback.Withdrawn(rows[0].Fields) {
		return storedDetail{}, time.Time{}, ErrMissing
	}
	version := rows[0].UpdateTime
	rows[0].Fields["updated_at"] = version
	row, err := storedProjection(rows[0].Fields)
	if err != nil {
		return storedDetail{}, time.Time{}, err
	}
	if version.IsZero() || row.ID != id || row.MergedInto != "" || row.Deleted {
		return storedDetail{}, time.Time{}, ErrMissing
	}
	if disclosure.NeedsProjection(rows[0].Fields) {
		row.mixedFields = rows[0].Fields
	}
	row.recordingIDs, err = ownerRecordingIDs(rows[0].Fields["v3_recording_ids"])
	return row, version, err
}

func ownerRecordingIDs(raw any) ([]string, error) {
	if raw == nil {
		return nil, nil
	}
	values, ok := raw.([]any)
	if !ok {
		return nil, ErrUnsupported
	}
	ids := make([]string, len(values))
	for i, value := range values {
		id, ok := value.(string)
		if !ok {
			return nil, ErrUnsupported
		}
		ids[i] = id
	}
	return ids, nil
}

func (row storedDetail) access() rules.Access {
	return rules.Access{
		Status: valueOr(row.Status, "completed"), Deleted: row.Deleted, Recording: row.Recording != nil && *row.Recording,
		Locked: row.Locked, Discarded: row.Discarded || row.Duplicate != "",
	}
}

// Pending batch captures and deferred rows can require additional reads or enrichment.
func (row storedDetail) canProjectLegacyPending() bool {
	return row.Status != nil && (*row.Status == "processing" || *row.Status == "in_progress") &&
		row.RecordLaneOwner == "" && !row.Deferred && row.Transcript == nil && !row.Compressed
}

func (s *Store) decodeDetail(owner string, row storedDetail, version time.Time, includeDiscarded, legacyPending bool) (Detail, error) {
	if err := row.checkAccess(includeDiscarded, legacyPending); err != nil {
		return Detail{}, err
	}
	return s.project(owner, row, version)
}

func (row storedDetail) checkAccess(includeDiscarded, legacyPending bool) error {
	switch rules.Detail(row.access(), includeDiscarded) {
	case rules.Missing:
		return ErrMissing
	case rules.Locked:
		return ErrLocked
	case rules.Unsupported:
		if !legacyPending {
			return ErrUnsupported
		}
	case rules.Visible:
	}
	return nil
}

func (s *Store) decodeListRow(owner string, row storedDetail, version time.Time, includeDiscarded bool) (Detail, error) {
	if row.Deleted || row.Discarded && !includeDiscarded {
		return Detail{}, ErrMissing
	}
	if row.Locked {
		row.Transcript = nil
		row.Compressed = false
		row.AppResults = nil
		if row.Protection == "enhanced" {
			row.Protection = ""
			detail, err := s.project(owner, row, version)
			if err != nil {
				return Detail{}, err
			}
			detail.Protection = "enhanced"
			return detail, nil
		}
	}
	return s.project(owner, row, version)
}

func (s *Store) project(owner string, row storedDetail, version time.Time) (Detail, error) {
	if row.BridgePending != nil ||
		row.RelevanceDecision != nil || !row.wait.deadline.IsZero() {
		return Detail{}, ErrUnsupported
	}
	return s.projectFields(owner, row, version)
}

// projectFields renders a row whose reader has already checked access and status.
func (s *Store) projectFields(owner string, row storedDetail, version time.Time) (Detail, error) {
	if row.CreatedAt.IsZero() || row.Structured == nil {
		return Detail{}, ErrUnsupported
	}
	parts, opened := row.Transcript.(openedEnhancedParts)
	compressed := row.Compressed
	if opened && row.Protection == "enhanced" {
		row.Transcript, row.Compressed = []any(parts), false
	} else if row.Protection != "" && row.Protection != "standard" {
		return Detail{}, crypt.ErrUnreadable
	}
	segments, err := s.decodeTranscript(owner, row)
	if err != nil {
		return Detail{}, err
	}
	detail := Detail{
		Recording: row.Recording, HomeHidden: row.HomeHidden, Derived: row.Derived,
		Language: row.Language, Emoji: row.Structured.Emoji, Category: category(row.Structured.Category), AppResults: row.AppResults,
		ID: row.ID, Title: noteTitle(row), Overview: row.Structured.Overview, Sections: row.Structured.Sections,
		Source: valueOr(row.Source, "omi"), Status: valueOr(row.Status, "completed"), CreatedAt: row.CreatedAt, UpdatedAt: version,
		StartedAt: row.StartedAt, FinishedAt: row.FinishedAt, FolderID: row.FolderID,
		Discarded: row.Discarded, Segments: segments, Starred: row.Starred, Locked: row.Locked, Compressed: compressed,
		Protection: row.Protection, Visibility: valueOr(row.Visibility, "private"),
	}
	if !row.Locked {
		detail.Events, detail.ActionItems = row.Structured.Events, row.Structured.ActionItems
	}
	if row.RecordedStart != nil && row.RecordedEnd != nil && !row.RecordedEnd.Before(*row.RecordedStart) {
		arrival, clock := row.Arrival, row.Clock
		if arrival == nil {
			arrival = &row.CreatedAt
		}
		if clock == nil {
			clock = new("legacy")
		}
		detail.StoredTiming = &conversations.Timing{Arrival: arrival, Start: row.RecordedStart, End: row.RecordedEnd, Clock: clock}
	}
	return detail, nil
}

func valueOr(value *string, fallback string) string {
	if value == nil {
		return fallback
	}
	return *value
}

func (s *Store) discloseOwner(tx docstore.TenantReadTx, budget *viewBudget, owner string, row storedDetail, version time.Time) (storedDetail, time.Time, error) {
	var err error
	if row.mixedFields != nil {
		cards := disclosure.New(speechReader{tx, budget, pageMarkers{}}, owner).WithClaimedSources()
		if row.hasMalformedEnhancedTranscript() {
			return mixedMetadata(cards, row, version)
		}
		var view readmodel.Row
		row, view, err = s.mixedStored(cards, owner, row.mixedFields, row)
		if err != nil {
			return storedDetail{}, time.Time{}, err
		}
		row.photoAllowed = cards.PhotoFilter(row.ID)
		if at, ok := view["updated_at"].(time.Time); ok {
			version = at
		}
	}
	return row, version, nil
}

func visibleFor(row *storedDetail, q conversations.DetailQuery) error {
	if err := row.checkSource(q.Source); err != nil {
		return err
	}
	return applyVisibility(row, q.Now, q.IncludeDiscarded && !q.DefaultDiscarded)
}
