package conversationviews

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homemode"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/pagecursor"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/pagefill"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/voicefacts"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// ListConfig is the list read's process configuration, read once by cmd/apid.
type ListConfig struct {
	// Cursor mints X-Omi-Next-Cursor; CursorEnabled is the conversation_list_cursor lever at 100.
	Cursor        pagecursor.Codec
	CursorEnabled bool
	// CursorPartial is that lever between 1 and 99: Python mints cursors for a uid cohort Go
	// does not compute, so the list stays on Python.
	CursorPartial bool
	// MaxDocuments and ReadBudget are the request's ListReadBudget (25,000 and 24 s by default).
	MaxDocuments int
	ReadBudget   time.Duration
	Home         readmodel.HomeConfig
	Zones        *rowfacts.ZoneCache
	// LiveRecapCohort is CONVERSATIONS_V3_LIVE_RECAP_COHORT, read by the detail route only.
	// LiveRecapSet is false when apid's environment does not carry it: the detail route then
	// serves a row only where the cohort cannot change the answer.
	LiveRecapCohort string
	LiveRecapSet    bool
	// ExperimentEnabled resolves the owner's pending-audio experiment on plain detail.
	ExperimentEnabled func(context.Context, apix.Call, string) bool
	// FreeHistory is the free-history-30d rule's payload when it admits the owner, for the
	// detail route only (readmodel/historygate). Nil hides nothing.
	FreeHistory func(context.Context, apix.Call) (payload string, on bool)
	// LeanSkip is OMI_LIST_LEAN_SKIP_ENABLED (unset, or anything but 0/false/off/no, is on):
	// a budgeted read without include_discarded refills through pagefill.Scout.
	LeanSkip bool
	// IndexedListReads is OMI_INDEXED_LIST_READS_ENABLED (1/true/on/yes). With it on, Python
	// writes X-Omi-Home-List-Transcript: 1 pages as ConversationListRow dumps
	// (convwire.EncodeCompactList); Go serves that only on the capture poll
	// (conversations.ListRefusal).
	IndexedListReads bool
	// Redis is EXISTS on the Redis that holds Python's client markers, the one Redis call
	// homemode makes (nil without Redis); Caches are homemode's
	// per-process caches; Env is homemode's environment, read once by cmd/apid.
	Redis  homemode.Exists
	Caches *homemode.Caches
	Env    func(string) (string, bool)
}

// listRead is the list composition's process state.
type listRead struct {
	cfg     ListConfig
	clk     clock.Clock
	metrics *ReadMetrics
	// source wraps each request's Source; nil in production, a read tally in the parity test.
	source func(readmodel.Source) readmodel.Source
	// blobAbsent replaces storedcodec.BlobAbsent in tests: with the lake bucket unset no
	// production row is blob-absent.
	blobAbsent func(readmodel.Stored) bool
}

// WithList wires the list read components and the counters they report to.
func (s *Store) WithList(cfg ListConfig, clk clock.Clock, m *ReadMetrics) *Store {
	s.list = &listRead{cfg: cfg, clk: clk, metrics: m}
	s.CardHome = cfg.Home
	return s
}

// Refusal reasons: fixed strings, one counter series each.
const (
	reasonUnprovable         = "unprovable"
	reasonWireUnproven       = "wire_unproven"
	reasonTranscript         = "transcript_unavailable"
	reasonRefillNonTimestamp = "refill_nontimestamp"
	reasonAdmissionUnread    = "admission_unread"
	reasonMarkerUnread       = "marker_unread"   // whether the owner deleted the conversation is unknown
	reasonDeletionUnread     = "deletion_unread" // whether part of the card was deleted is unknown
	reasonPairingUnknown     = "pairing_unknown"
	reasonUnsupported        = "unsupported_shape"
	reasonWireInvalid        = "wire_invalid"
	reasonVisibleRaises      = "visible_raises"
	reasonRowprepRaises      = "rowprep_raises"
	reasonPendingAudioList   = "pending_audio_card"
	reasonRedisUnset         = "redis_unset"
	reasonCutoffMissing      = "cutoff_missing"
	reasonHomeRaises         = "home_raises" // homeproject.RaiseError: one label, whatever field raised
	routeList                = "list"
)

// refusal is a reason the request answers a typed error, never a row.
type refusal struct {
	reason string
	err    error // conversations.ErrRefused or conversations.ErrPythonRaises
}

func (r refusal) Error() string { return "conversation read: " + r.reason }
func (r refusal) Unwrap() error { return r.err }

func refuse(reason string) error { return refusal{reason, conversations.ErrRefused} }
func raise(reason string) error  { return refusal{reason, conversations.ErrPythonRaises} }

// classify maps a component error to the unit's typed errors, or returns it unchanged.
func classify(err error) error {
	var known refusal
	var home *homeproject.RaiseError
	switch {
	case err == nil || errors.As(err, &known):
		return err
	case errors.Is(err, pagefill.ErrUnsupported):
		return refusal{reasonUnsupported, conversations.ErrUnsupported}
	case errors.Is(err, context.Canceled):
		return err // The client left; its unfinished marker read is not a refusal.
	case errors.Is(err, readmodel.ErrMarkerUnread):
		return refuse(reasonMarkerUnread)
	case errors.Is(err, disclosure.ErrUnread):
		return refuse(reasonDeletionUnread)
	case errors.Is(err, disclosure.ErrPairingUnknown):
		return refuse(reasonPairingUnknown)
	case errors.Is(err, readmodel.ErrUnprovable):
		return refuse(reasonUnprovable)
	case errors.Is(err, convwire.ErrUnproven):
		return refuse(reasonWireUnproven)
	case errors.Is(err, convwire.ErrInvalid):
		return raise(reasonWireInvalid)
	case errors.Is(err, rowvisible.ErrPythonRaises):
		return raise(reasonVisibleRaises)
	case errors.As(err, &home):
		return raise(reasonHomeRaises)
	case errors.Is(err, pagefill.ErrRefillNotTimestamp):
		return refuse(reasonRefillNonTimestamp)
	}
	return err
}

// ListPage serves GET /v1/conversations at offset 0 or with a cursor through the read
// components, as routers/conversations.py get_conversations does: the Home negotiation
// (homemode), the page fill, the projection and the wire. An offset page stays on Python.
func (s *Store) ListPage(ctx context.Context, call apix.Call, f conversations.Filter) (conversations.ListPage, error) {
	page, cause, err := s.listPage(ctx, call, f)
	err = classify(err)
	var r refusal
	switch {
	case errors.As(err, &r):
		s.list.metrics.refused(routeList, r)
	case err == nil && page.Truncated:
		s.list.metrics.truncated(routeList, cause)
	}
	return page, err
}

// listRequest is the request after get_conversations' parameter handling.
func listRequest(owner string, f conversations.Filter, now time.Time) readmodel.ListRequest {
	req := readmodel.ListRequest{
		Owner: owner, Limit: f.Limit, Offset: f.Offset, Statuses: f.Statuses, Sources: f.Sources, SourcesSent: f.SourcesSent,
		IncludeDiscarded: f.IncludeDiscarded, Start: f.Start, End: f.End, StartNaive: f.StartNaive, EndNaive: f.EndNaive,
		Starred: f.Starred, Cursor: f.Cursor, Now: now,
	}
	if f.Folder != "" {
		req.FolderID = &f.Folder
	}
	if f.HomeMode != "" {
		req.HomeModeHeader = &f.HomeMode
	}
	return req
}

// defaultHome is get_conversations' default_home: no reveal and no date range.
func defaultHome(f conversations.Filter) bool {
	return f.HideHome && f.Start == nil && f.End == nil
}

func (s *Store) listPage(ctx context.Context, call apix.Call, f conversations.Filter) (conversations.ListPage, string, error) {
	l := s.list
	// conversations.ShapeReason answers the URL map's question with this same decision.
	levers := conversations.ShapeLevers{CursorPartial: l.cfg.CursorPartial, IndexedListReads: l.cfg.IndexedListReads}
	if reason := conversations.ListRefusal(f, levers); reason != "" {
		return conversations.ListPage{}, "", refusal{reason, conversations.ErrUnsupported}
	}
	owner, now := call.Tenant(), l.clk.Now()
	req := listRequest(owner, f, now)
	fresh := readmodel.Budget{MaxDocuments: l.cfg.MaxDocuments, ReadDeadline: now.Add(l.cfg.ReadBudget)}
	// Every read of the request, the deletion fence included, ends at the read deadline.
	ctx, cancel := context.WithTimeout(ctx, l.cfg.ReadBudget)
	defer cancel()
	// Without the default Home, Resolve needs no facts: it reports only the header echo.
	mode := homemode.Resolve(req, homemode.Facts{})
	if !now.Before(fresh.ReadDeadline) {
		// _within_list_page_deadline: a read that would start past the deadline reads nothing
		// and answers an empty page that may have more, truncated, on the legacy arm.
		return listPage(readmodel.PageResult{HasMore: true, Truncated: true}, nil, mode), "deadline", nil
	}
	asked := mode
	var b readmodel.Budget
	var result readmodel.PageResult
	var admissions map[string]readmodel.Admission
	var loader, filled bool
	var faults []homemode.Fault
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		b, loader, mode, faults = fresh, false, asked, nil
		var err error
		if defaultHome(f) {
			// read_page's negotiation, in the page's own fenced read.
			if mode, err = s.homeMode(ctx, tx, f, req, &faults); err != nil {
				return err
			}
		}
		if result, mode, err = s.fillUnmarked(ctx, tx, req, mode, &b, &loader); err != nil {
			return err
		}
		filled = true
		admissions, err = s.listAdmissions(tx, result.Rows, &b, &result.Truncated, now)
		return err
	})
	l.metrics.homeFaults(faults)
	var refused refusal
	if err != nil && !errors.As(err, &refused) && pastDeadline(ctx, err, l.clk, &b) {
		// A read the deadline stops serves Python's prefix: the filled page, or none.
		if !filled {
			result = readmodel.PageResult{HasMore: true}
		}
		result.Truncated, err = true, nil
	}
	if err != nil {
		return conversations.ListPage{}, "", err
	}
	body, err := s.projectList(result.Rows, admissions, mode.ShowHeld, conversations.Compacted(f, levers), now)
	if err != nil {
		return conversations.ListPage{}, "", err
	}
	cause := "deadline"
	switch {
	case loader:
		cause = "loader"
	case b.Charged > b.MaxDocuments:
		cause = "documents"
	}
	return listPage(result, body, mode), cause, nil
}

// homeMode is read_page's negotiation for the default Home: homemode's facts, read in the
// page's fenced transaction, then the arm. It refuses what Python answers with a write or an
// experiment Go does not read. The degraded reads it made, which Python records as fallbacks,
// go to faults for the caller to count once the transaction is done.
func (s *Store) homeMode(ctx context.Context, tx docstore.TenantReadTx, f conversations.Filter, req readmodel.ListRequest, faults *[]homemode.Fault) (readmodel.HomeMode, error) {
	l := s.list
	if l.cfg.Redis == nil {
		return readmodel.HomeMode{}, refuse(reasonRedisUnset)
	}
	facts := homemode.ReadFacts(ctx, tx, l.cfg.Redis, l.cfg.Caches, req, l.cfg.Env)
	*faults = facts.Faults
	if facts.CutoffRead == homemode.CutoffMissing {
		// home_visibility_index.cutoff certifies and creates the cutoff (a write Go does not
		// make) and answers the indexed arm.
		return readmodel.HomeMode{}, refusal{reasonCutoffMissing, conversations.ErrUnsupported}
	}
	mode := homemode.Resolve(req, facts)
	platform := strings.ToLower(strings.TrimSpace(f.Platform))
	if mode.V3Home && f.Offset == 0 && f.Cursor == nil && (platform == "ios" || platform == "android") {
		// Experiment pending_audio_card: Python asks its flag store, which Go does not read,
		// whether to put an unstored card first (_pending_audio_served).
		return readmodel.HomeMode{}, refusal{reasonPendingAudioList, conversations.ErrUnsupported}
	}
	return mode, nil
}

// projectList is finish_page without the heal: each row through homeproject.ListRow with its
// admission, then the wire (the compact one under get_conversations' preserve_unknown).
func (s *Store) projectList(rows []readmodel.Row, admissions map[string]readmodel.Admission, showHeld, compact bool, now time.Time) (json.RawMessage, error) {
	served := make([]readmodel.Served, 0, len(rows))
	for _, row := range rows {
		in := readmodel.ListRowInputs{ShowHeld: showHeld, Now: now, Config: s.list.cfg.Home}
		if id, ok := row["id"].(string); ok {
			if state, found := admissions[id]; found {
				in.Admission = &state
			}
		}
		out, err := homeproject.ListRow(row, in)
		if err != nil {
			return nil, err
		}
		served = append(served, out)
	}
	if compact {
		return convwire.EncodeCompactList(served, s.ObserveDamage)
	}
	return convwire.EncodeList(served, s.ObserveDamage)
}

// listPage is the served page: the encoded rows, list_page_headers.apply's inputs, and the
// X-Omi-Home-Page-Mode answer when the request sent a mode.
func listPage(result readmodel.PageResult, body json.RawMessage, mode readmodel.HomeMode) conversations.ListPage {
	if body == nil {
		body = json.RawMessage("[]")
	}
	page := conversations.ListPage{
		Body: body, PageSize: result.StorageRows, HasMore: result.HasMore,
		NextCursor: result.NextCursor, Truncated: result.Truncated,
	}
	if mode.Echo {
		page.HomeMode = mode.Arm
	}
	return page
}

// fill is get_conversations_without_photos (legacy) or get_home_hybrid_conversations (indexed)
// over one read snapshot, each row prepared as prepare_conversation_for_read does. It returns
// the mode that served: an indexed cursor no scope accepts restarts legacy at page one, as
// Python's HomeCursorInvalid does. It hides the rows hide knows to be deleted and adds each
// row it prepares to hide, unchecked.
func (s *Store) fill(ctx context.Context, tx docstore.TenantReadTx, req readmodel.ListRequest, mode readmodel.HomeMode, hide *hidden, b *readmodel.Budget, loader *bool) (readmodel.PageResult, readmodel.HomeMode, error) {
	l, owner, now := s.list, req.Owner, req.Now
	src := convstore.New(tx, owner, b)
	if l.source != nil {
		src = l.source(src)
	}
	src = hiddenSource{src, hide}
	facts := rowfacts.New(tx, owner, s.codec, l.clk, l.cfg.Zones, b)
	facts.SuggestableVoices = voicefacts.New(tx, owner, s.codec, l.clk, b)
	reveal := func(raw any, compressed bool) (any, error) {
		return storedcodec.RevealJSON(s.codec, owner, raw, compressed)
	}
	capture := len(req.Statuses) == 1 && req.Statuses[0] == "in_progress"
	hideHome := !req.IncludeDiscarded && !req.SourcesSent && req.FolderID == nil && req.Starred == nil &&
		strings.Join(req.Statuses, ",") == "processing,completed"
	cur, mode := s.position(req, mode)
	if cur != nil || mode.Cutoff != nil {
		req.Offset = 0 // an accepted cursor replaces the offset; the indexed read takes none
	}
	opts := readmodel.Visibility{
		IncludeDiscarded: req.IncludeDiscarded, Presentation: true, IncludeRecordings: capture,
		HideHome: hideHome, CaptureOnly: capture, ShowHeld: mode.ShowHeld, Now: now,
	}
	visible := func(fields map[string]any) (bool, error) { return rowvisible.Visible(fields, opts) }
	var scout func(map[string]any) bool
	if l.cfg.LeanSkip {
		scout = pagefill.Scout(capture, hideHome)
	}
	prepare := func(st readmodel.Stored) (readmodel.Row, bool, error) {
		hide.marked.add(st)
		if playback.Withdrawn(st.Fields) {
			return nil, false, nil // page_views drops the row after paging, so its place stays used
		}
		var spent error
		t, err := s.listTranscript(&st, owner, capture, s.parts(ctx, tx, st.ID, b, &spent), tx, b)
		if errors.Is(err, disclosure.ErrHidden) {
			return nil, false, nil
		}
		if err != nil {
			return nil, false, classify(err)
		}
		if spent != nil {
			*loader = true
			return nil, false, spent
		}
		if t.Outcome == "unavailable" {
			// Python raises here (a multipart part missing or corrupt, a lake pointer): 500.
			return nil, false, raise(reasonTranscript)
		}
		// document_data_with_revision: the stored fields plus the revision as updated_at.
		st.Fields = maps.Clone(st.Fields)
		if !st.UpdateTime.IsZero() {
			st.Fields["updated_at"] = st.UpdateTime
		}
		row, ok, err := rowprep.Prepare(st, t, owner, s.codec, reveal, facts, now)
		return row, ok, rowprepError(err)
	}
	mint := func(p readmodel.Position, branch string) string { return s.mintCursor(req, mode, p, branch) }
	result, err := pagefill.Fill(src, req, mode, nil, cur, visible, scout, prepare, mint, b, l.clk)
	return result, mode, err
}

// rowprepError keeps the refusals a page knows. Any other failure is one Python raises.
func rowprepError(err error) error {
	if err == nil || errors.Is(err, readmodel.ErrBudgetExhausted) || errors.Is(err, readmodel.ErrUnprovable) {
		return err
	}
	return raise(reasonRowprepRaises)
}

// scope is the cursor scope of the arm that serves: the legacy list scope, or the indexed
// Home scope of one branch.
func (s *Store) scope(req readmodel.ListRequest, mode readmodel.HomeMode, branch string) string {
	if mode.Cutoff == nil {
		return pagecursor.Scope(pagecursor.ListScope(req, false, "", nil))
	}
	return pagecursor.Scope(pagecursor.ListScope(req, true, branch, mode.Cutoff))
}

// position decodes the request's cursor. The legacy read ignores it with the cursor lever off
// and falls back to the offset on a cursor it does not accept; the indexed read tries the
// recent scope, then the tail scope, and on neither restarts legacy at page one
// (HomeCursorInvalid).
func (s *Store) position(req readmodel.ListRequest, mode readmodel.HomeMode) (*readmodel.Position, readmodel.HomeMode) {
	if req.Cursor == nil || mode.Restart {
		return nil, mode
	}
	codec, now := s.list.cfg.Cursor, req.Now
	if mode.Cutoff == nil {
		if !s.list.cfg.CursorEnabled {
			return nil, mode // cursor_enabled is false: Python ignores the cursor and reads by offset
		}
		if p, err := codec.Decode(*req.Cursor, s.scope(req, mode, ""), now); err == nil {
			return &p, mode
		}
		return nil, mode
	}
	for _, branch := range []string{"recent", "tail"} {
		if p, err := codec.Decode(*req.Cursor, s.scope(req, mode, branch), now); err == nil {
			return &p, mode
		}
	}
	mode.Arm, mode.Cutoff, mode.Restart = "legacy", nil, true
	return nil, mode
}

// parts is the multipart pointer loader (transcript_multipart.Manifest.load_parts): each part's
// stored blob in manifest order, nil for a part that does not exist. Like Python it refuses
// before any read when the manifest holds more parts than the budget has left, then charges
// every part, misses included. Preserve read errors separately from invalid or missing data
// so a failed lookup cannot be mistaken for an unreadable row.
func (s *Store) parts(ctx context.Context, tx docstore.TenantReadTx, id string, b *readmodel.Budget, spent *error) func(map[string]any) ([]any, error) {
	return func(manifest map[string]any) ([]any, error) {
		var keys []any
		if list, isList := manifest["parts"].([]any); isList {
			keys = list
		}
		if len(keys) > b.MaxDocuments-b.Charged {
			*spent = readmodel.ErrBudgetExhausted
			return nil, *spent
		}
		b.Charged += len(keys)
		blobs := make([]any, 0, len(keys))
		for _, raw := range keys {
			key, ok := raw.(string)
			if !ok {
				return nil, storedcodec.ErrUndecodable
			}
			var part map[string]any
			found, err := tx.Get([]string{"conversations", id, "transcript_parts", key}, &part)
			if err != nil {
				*spent = err
				if s.list != nil && pastDeadline(ctx, err, s.list.clk, b) {
					*spent = readmodel.ErrBudgetExhausted
				}
				return nil, err
			}
			if !found {
				blobs = append(blobs, nil)
				continue
			}
			blobs = append(blobs, part["blob"])
		}
		return blobs, nil
	}
}

// pastDeadline is a failed read that counts as budget exhaustion: one at or past the read
// deadline, or one the deadline cancelled.
func pastDeadline(ctx context.Context, err error, clk clock.Clock, b *readmodel.Budget) bool {
	return errors.Is(err, context.DeadlineExceeded) || errors.Is(ctx.Err(), context.DeadlineExceeded) ||
		!b.ReadDeadline.IsZero() && !clk.Now().Before(b.ReadDeadline)
}

func (s *Store) mintCursor(req readmodel.ListRequest, mode readmodel.HomeMode, p readmodel.Position, branch string) string {
	l, now := s.list, req.Now

	// cursor_enabled = indexed_home or strict_cursor or the lever (conversations.py:1575).
	if !l.cfg.CursorEnabled && mode.Cutoff == nil {
		return ""
	}
	token, err := l.cfg.Cursor.Encode(p, s.scope(req, mode, branch), now)
	if err != nil {
		return "" // encode_cursor failed: Python omits the cursor
	}
	return token
}
